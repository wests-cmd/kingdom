"""Configurable model providers; credentials stay in environment variables."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx

from backend.integrations.ollama.client import OllamaClient
from backend.routing.model_router import ModelRouter


@dataclass
class ModelResult:
    provider: str
    model: str
    text: str
    usage: dict

    def export(self):
        return {"provider": self.provider, "model": self.model, "text": self.text, "usage": self.usage}


class ModelService:
    def __init__(self):
        self.router = ModelRouter()
        self.ollama = OllamaClient()
        self.openai_url = os.getenv("KINGDOM_OPENAI_COMPATIBLE_URL", "").rstrip("/")
        self.openai_key = os.getenv("KINGDOM_OPENAI_COMPATIBLE_API_KEY", "")
        self.default_provider = os.getenv("KINGDOM_MODEL_PROVIDER", "disabled")
        self.fallback_model = os.getenv("KINGDOM_MODEL_FALLBACK", "")
        self.usage = {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "estimated_cost_usd": 0.0}

    async def health(self):
        ollama = await self.ollama.health()
        return {"default_provider": self.default_provider, "ollama": ollama, "openai_compatible": {"configured": bool(self.openai_url and self.openai_key)}, "usage": self.usage}

    def _legacy_ollama_capacity_inventory(self):
        """Project the legacy endpoint into the existing saved-profile capacity pool."""
        from backend.models.capacity import ModelCapacity
        from backend.models.planner_routing import automatic_hosting_allowed, hosting
        from backend.models.profiles import ModelProfiles, normalize_model_endpoint
        from backend.runtime.agent_activity import AgentRejection
        from backend.storage.db import db

        try:
            endpoint = normalize_model_endpoint(self.ollama.base_url)
            configured = ModelProfiles(db).list()
        except (KeyError, TypeError, ValueError):
            raise AgentRejection('model_capacity_configuration_conflict') from None

        matching = []
        for profile in configured:
            try:
                if normalize_model_endpoint(profile.get('endpoint')) == endpoint:
                    matching.append(profile)
            except (TypeError, ValueError):
                continue

        candidate = {
            'id': 'legacy-ollama',
            'provider': 'ollama',
            'endpoint': endpoint,
            'max_parallel': 1,
            'hosting': 'auto',
        }
        if matching:
            computer_ids = []
            hosting_modes = set()
            configured_hosting_modes = set()
            limits = []
            try:
                for profile in matching:
                    computer_id = profile.get('computer_id') or None
                    if computer_id is not None and not isinstance(computer_id, str):
                        raise ValueError('invalid computer identity')
                    computer_ids.append(computer_id)
                    configured_hosting = profile.get('hosting', 'auto')
                    if configured_hosting not in {'auto', 'local', 'cloud'}:
                        raise ValueError('invalid hosting consent')
                    configured_hosting_modes.add(configured_hosting)
                    hosting_modes.add(hosting(profile))
                    limit = profile.get('max_parallel', 1)
                    if type(limit) is not int or not 1 <= limit <= 4:
                        raise ValueError('invalid concurrency limit')
                    limits.append(limit)
            except (KeyError, TypeError, ValueError):
                raise AgentRejection('model_capacity_configuration_conflict') from None

            if (len(set(computer_ids)) != 1 or len(hosting_modes) != 1
                    or len(configured_hosting_modes) != 1):
                raise AgentRejection('model_capacity_configuration_conflict')
            computer_id = computer_ids[0]
            if computer_id:
                candidate['computer_id'] = computer_id
            candidate['hosting'] = next(iter(configured_hosting_modes))
            candidate['max_parallel'] = min(limits)

        if not automatic_hosting_allowed(candidate):
            raise AgentRejection('model_remote_requires_cloud_consent')

        try:
            key = ModelCapacity._key(candidate)
            relevant = [profile for profile in configured if ModelCapacity._key(profile) == key]
        except (AttributeError, KeyError, TypeError, ValueError):
            raise AgentRejection('model_capacity_configuration_conflict') from None
        return candidate, configured, relevant, matching

    def require_legacy_local_ollama_headroom(self, profile=None):
        """Apply the saved owner hosting classification before legacy local inference."""
        from backend.models.capacity import require_local_headroom
        if profile is None:
            profile, _, _, _ = self._legacy_ollama_capacity_inventory()
        require_local_headroom(profile)

    @asynccontextmanager
    async def legacy_ollama_admission(self):
        """Hold the existing per-server slot and fence its saved capacity inventory."""
        from backend.models.capacity import ModelCapacity, capacity
        from backend.models.profile_fence import require_current_profile
        from backend.runtime.agent_activity import AgentRejection

        candidate, configured, selected_profiles, selected_endpoint_profiles = self._legacy_ollama_capacity_inventory()
        admission = capacity.acquire([candidate], server_profiles=configured)
        try:
            await admission.__aenter__()
        except (AttributeError, KeyError, TypeError, ValueError):
            raise AgentRejection('model_capacity_configuration_conflict') from None
        try:
            current_candidate, _, current_profiles, current_endpoint_profiles = self._legacy_ollama_capacity_inventory()
            if (ModelCapacity._key(current_candidate) != ModelCapacity._key(candidate)
                    or {profile.get('id') for profile in current_profiles}
                    != {profile.get('id') for profile in selected_profiles}
                    or {profile.get('id') for profile in current_endpoint_profiles}
                    != {profile.get('id') for profile in selected_endpoint_profiles}):
                raise AgentRejection('model_capacity_configuration_conflict')
            current_by_id = {profile.get('id'): profile for profile in current_profiles}
            endpoint_profile_ids = {profile.get('id') for profile in selected_endpoint_profiles}
            for selected in selected_endpoint_profiles:
                current = current_by_id.get(selected.get('id'))
                if current is None:
                    raise AgentRejection('model_capacity_configuration_conflict')
                try:
                    require_current_profile(selected, current)
                except ValueError:
                    raise AgentRejection('model_capacity_configuration_conflict') from None
            for selected in selected_profiles:
                if selected.get('id') in endpoint_profile_ids:
                    continue
                current = current_by_id.get(selected.get('id'))
                if current is None or any(
                    current.get(field) != selected.get(field)
                    for field in ('endpoint', 'computer_id', 'max_parallel')
                ):
                    raise AgentRejection('model_capacity_configuration_conflict')
            self.require_legacy_local_ollama_headroom(current_candidate)
            yield current_candidate
        finally:
            await admission.__aexit__(None, None, None)

    async def generate(self, prompt, model=None, provider=None, profile=None, images=None):
        if not profile and not model and not provider:
            from backend.models.profiles import ModelProfiles
            from backend.storage.db import db
            if ModelProfiles(db).list():
                profile = 'auto'
        if profile:
            return await self._generate_profile(prompt, profile, images or [])
        from backend.runtime.attachments import compact_text
        prompt = compact_text(prompt, budget=24000)['text']
        provider = provider or self.default_provider
        model = model or self.router.route(prompt)
        if provider == "ollama":
            async with self.legacy_ollama_admission():
                payload = await self.ollama.generate(model, prompt)
            result = ModelResult("ollama", model, payload.get("response", ""), {"prompt_tokens": payload.get("prompt_eval_count", 0), "completion_tokens": payload.get("eval_count", 0)})
        elif provider == "openai_compatible":
            result = await self._generate_openai_compatible(model, prompt)
        else:
            raise RuntimeError("No model provider is configured; set KINGDOM_MODEL_PROVIDER")
        self._record(result.usage)
        return result.export()

    async def _generate_profile(self, prompt, ident, images):
        from backend.models.profiles import ModelProfiles
        from backend.storage.db import db
        from backend.models.capacity import capacity
        profiles = ModelProfiles(db)
        configured = profiles.list()
        pooled = isinstance(ident, str) and ident.startswith('pool:')
        if ident == 'auto':
            from backend.models.selection import eligible_profiles
            candidates = await eligible_profiles([profiles.get(p['id'], credential=True) for p in configured],
                                                 characters=len(prompt), images=bool(images))
        elif pooled:
            group = ident.removeprefix('pool:')
            if not group:
                raise ValueError('Select a named model pool')
            from backend.models.selection import eligible_profiles
            pool_profiles = [profiles.get(p['id'], credential=True) for p in configured if p.get('pool_group') == group]
            candidates = await eligible_profiles(pool_profiles, characters=len(prompt), images=bool(images))
            if not candidates:
                raise ValueError('No eligible model connections in this pool; review hosting consent, installed models and context limits')
        else:
            candidate = profiles.get(ident)
            if images and not candidate.get('vision'):
                raise ValueError('Select a vision-capable model profile to inspect image contents')
            candidates = [candidate]
        async with capacity.acquire(candidates, server_profiles=configured) as selected:
            profile = profiles.get(selected['id'], credential=True)
            from backend.models.profile_fence import require_current_profile
            require_current_profile(selected, profile, automatic=ident == 'auto' or pooled)
            result = await self._generate_connection(prompt, profile, images)
            if ident == 'auto':
                from backend.models.selection import selection_reason
                result['selection'] = selection_reason(profile)
                from backend.models.decision_selectors import shadow_models
                result['selection']['decision_selector'] = shadow_models(candidates)
            return result

    async def _generate_connection(self, prompt, profile, images):
        from backend.runtime.attachments import compact_text
        from backend.models.profiles import model_tls_context, validate_model_profile_transport
        from backend.models.capacity import require_local_headroom
        import base64
        endpoint = validate_model_profile_transport(profile)
        ident = profile['id']
        if images and not profile.get('vision'):
            raise ValueError('Select a vision-capable model profile to inspect image contents')
        limit = min(400000, max(4000, profile.get('context_characters', 24000)))
        context = compact_text(prompt, budget=limit)
        headers = {'Authorization': 'Bearer ' + profile['api_key']} if profile['api_key'] else {}
        if profile['provider'] == 'ollama':
            body = {'model': profile['model'], 'prompt': context['text'], 'stream': False}
            if profile.get('ollama_think') is not None:
                body['think'] = profile['ollama_think']
            options = {}
            if 'num_ctx' in profile: options['num_ctx'] = profile['num_ctx']
            if 'max_output_tokens' in profile: options['num_predict'] = profile['max_output_tokens']
            if options: body['options'] = options
            if images: body['images'] = [base64.b64encode(data).decode() for data in images]
            path = '/api/generate'
        else:
            content = context['text'] if not images else [{'type': 'text', 'text': context['text']}] + [
                {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + base64.b64encode(data).decode()}} for data in images]
            body = {'model': profile['model'], 'messages': [{'role': 'user', 'content': content}], 'stream': False}
            if 'max_output_tokens' in profile: body['max_tokens'] = profile['max_output_tokens']
            path = '/chat/completions'
        async with httpx.AsyncClient(timeout=profile.get('timeout_seconds', 120), follow_redirects=False, trust_env=False, verify=model_tls_context(profile)) as client:
            require_local_headroom(profile)
            response = await client.post(endpoint + path, headers=headers, json=body)
            response.raise_for_status(); payload = response.json()
        if profile['provider'] == 'ollama':
            if payload.get('done') is False or payload.get('done_reason') == 'length':
                raise RuntimeError('Configured model returned an incomplete response; review the output budget')
            text = payload.get('response')
            usage = {'prompt_tokens': payload.get('prompt_eval_count', 0),
                     'completion_tokens': payload.get('eval_count', 0)}
            usage['total_tokens'] = usage['prompt_tokens'] + usage['completion_tokens']
        else:
            choice = payload['choices'][0]
            if choice.get('finish_reason') == 'length':
                raise RuntimeError('Configured model returned an incomplete response; review the output budget')
            text, usage = choice['message']['content'], payload.get('usage', {})
        if not isinstance(text, str) or not text.strip(): raise RuntimeError('Configured model returned no text')
        result = ModelResult(profile['provider'], profile['model'], text, usage)
        self._record(result.usage)
        return {**result.export(), 'profile': ident, 'context': {k:v for k,v in context.items() if k != 'text'}}

    async def plan_chat(self, prompt, profile='auto', hosting=None, profile_revision=None):
        """Plan through chat connections; coding models are not planner fallbacks."""
        request = {'messages': [
            {'role': 'system', 'content': 'You are Kingdom’s planning assistant. Identify uncertainty, ask a specific question when needed, and reconsider the answer before proposing work. Never execute or grant authority.'},
            {'role': 'user', 'content': prompt}]}
        if profile_revision is not None:
            request['_kingdom_profile_revision'] = profile_revision
        payload = await self.chat(profile, request, planner=True, **({'planner_hosting': hosting} if hosting else {}))
        choice = payload['choices'][0]
        if choice.get('finish_reason') == 'length':
            raise RuntimeError('Planner response was incomplete')
        return {'text': choice['message']['content'], 'profile': payload['kingdom_profile']}

    async def chat(self, ident, request, *, planner=False, planner_hosting=None):
        """Forward a complete chat/tool conversation to one owner-approved computer."""
        from backend.models.profiles import ModelProfiles
        from backend.models.profiles import model_tls_context, validate_model_profile_transport
        from backend.models.capacity import capacity, require_local_headroom
        from backend.storage.db import db
        profiles = ModelProfiles(db)
        configured = profiles.list()
        has_images = any(isinstance(m.get('content'), list) and any(
            isinstance(part, dict) and part.get('type') in {'image_url', 'input_image', 'image'}
            for part in m['content']) for m in request['messages'])
        automatic = not ident or ident == 'auto'
        pooled = isinstance(ident, str) and ident.startswith('pool:')
        if automatic:
            import json
            from backend.models.selection import eligible_profiles
            candidates = await eligible_profiles([profiles.get(p['id'], credential=True) for p in configured],
                characters=len(json.dumps(request['messages'])), images=has_images, tools=bool(request.get('tools')))
            if not candidates:
                from backend.models.selection import ModelSelectionError
                raise ModelSelectionError('No reachable eligible model connection fits this request. Check tool support, installed models, model host connectivity and context limits in coding setup.')
        elif pooled:
            group = ident.removeprefix('pool:')
            if not group:
                raise ValueError('Select a named model pool')
            import json
            from backend.models.selection import eligible_profiles, ModelSelectionError
            pool_profiles = [profiles.get(p['id'], credential=True) for p in configured if p.get('pool_group') == group]
            candidates = await eligible_profiles(pool_profiles, characters=len(json.dumps(request['messages'])),
                images=has_images, tools=bool(request.get('tools')))
            if not candidates:
                raise ModelSelectionError('No reachable eligible model connection in this pool; review hosting consent, capabilities and context limits')
        else:
            candidates = [profiles.get(ident)]
            if has_images and not candidates[0].get('vision'):
                raise ValueError('Select a vision-capable model connection for images')
        if planner:
            candidates = [p for p in candidates if 'codex' not in str(p.get('model', '')).casefold()
                          and 'codex' not in p['id'].casefold()]
            if not candidates:
                raise ValueError('Configure a non-Codex chat model for planning')
        measured=False
        if automatic and request.get('_kingdom_prefer_measured') is True and not has_images and not request.get('tools') and not planner:
            from backend.models.assistant_benchmark import AssistantBenchmarks, prefer_measured
            ranked=prefer_measured(candidates,AssistantBenchmarks(db).list())
            measured=ranked is not candidates
            candidates=ranked
        async with capacity.acquire(candidates, server_profiles=configured) as selected:
            profile = profiles.get(selected['id'], credential=True)
            from backend.models.profile_fence import require_current_profile
            require_current_profile(selected, profile, automatic=automatic or pooled)
            endpoint = validate_model_profile_transport(profile)
            if '_kingdom_profile_revision' in request and (
                    profile.get('updated_at')!=request['_kingdom_profile_revision'] or profile.get('disabled')):
                raise ValueError('The approved model connection changed; review a new request')
            import json
            if planner and ('codex' in profile['model'].casefold() or 'codex' in profile['id'].casefold()):
                raise ValueError('Planner model changed; select a non-Codex chat connection')
            if planner_hosting is not None:
                from backend.models.planner_routing import hosting
                if hosting(profile) != planner_hosting:
                    raise ValueError('Planner hosting changed; review the connection')
            if len(json.dumps(request['messages'])) > profile.get('context_characters', 24000):
                raise ValueError('Conversation exceeds this model connection context budget')
            body = {key: value for key, value in request.items()
                    if key in {'messages', 'tools', 'tool_choice', 'temperature', 'top_p', 'reasoning_effort', 'parallel_tool_calls', 'response_format'}}
            if (profile.get('tool_choice_mode') == 'required_pending'
                    and request.get('tool_evidence_pending') is True and body.get('tools')
                    and body.get('tool_choice', 'auto') == 'auto'):
                # Transport constraint only. Normal argument, grant and receipt checks still decide execution.
                body['tool_choice'] = 'required'
            body.update(model=profile['model'], stream=False,
                        max_tokens=min(request.get('max_tokens') or request.get('max_completion_tokens') or profile.get('max_output_tokens', 2048),
                                       profile.get('max_output_tokens', 2048)))
            if profile['provider'] == 'ollama':
                from backend.models.ollama_chat import request_body
                body = request_body(profile, request, body['max_tokens'])
                path = '/api/chat'
            else:
                path = '/chat/completions'
            headers = {'Authorization': 'Bearer ' + profile['api_key']} if profile['api_key'] else {}
            async with httpx.AsyncClient(timeout=profile.get('timeout_seconds', 120), follow_redirects=False, trust_env=False, verify=model_tls_context(profile)) as client:
                require_local_headroom(profile)
                response = await client.post(endpoint + path, json=body, headers=headers)
                response.raise_for_status()
                payload = response.json()
            if profile['provider'] == 'ollama':
                from backend.models.ollama_chat import response_payload
                payload = response_payload(profile, payload, request)
            if not payload.get('choices'):
                raise RuntimeError('Configured model returned no chat choices')
            payload['kingdom_profile'] = profile['id']
            if automatic:
                from backend.models.selection import selection_reason
                payload['kingdom_selection'] = selection_reason(profile)
                if measured:payload['kingdom_selection']['reason']='Selected a reachable eligible profile with fresh passing synthetic text benchmark and lowest recorded latency; not a general quality ranking.'
                from backend.models.decision_selectors import shadow_models
                payload['kingdom_selection']['decision_selector'] = shadow_models(candidates)
            self._record(payload.get('usage') or {})
            return payload

    async def _stream_admitted(self, prompt, model=None, provider=None):
        """Stream only after the caller has acquired legacy_ollama_admission."""
        provider = provider or self.default_provider
        model = model or self.router.route(prompt)
        if provider != "ollama":
            raise RuntimeError("Streaming currently requires the Ollama provider")
        async for token in self.ollama.stream(model, prompt):
            yield token

    async def stream(self, prompt, model=None, provider=None):
        provider = provider or self.default_provider
        if provider != "ollama":
            raise RuntimeError("Streaming currently requires the Ollama provider")
        async with self.legacy_ollama_admission():
            async for token in self._stream_admitted(prompt, model, provider):
                yield token

    async def _generate_openai_compatible(self, model, prompt):
        if not self.openai_url or not self.openai_key:
            raise RuntimeError("OpenAI-compatible provider is not configured")
        from backend.models.profiles import model_tls_context, normalize_model_endpoint
        endpoint = normalize_model_endpoint(self.openai_url)
        headers = {"Authorization": f"Bearer {self.openai_key}"}
        body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False}
        async with httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False, verify=model_tls_context({})) as client:
            response = await client.post(f"{endpoint}/chat/completions", headers=headers, json=body)
            response.raise_for_status()
        payload = response.json()
        usage = payload.get("usage", {})
        return ModelResult("openai_compatible", model, payload["choices"][0]["message"]["content"], {"prompt_tokens": usage.get("prompt_tokens", 0), "completion_tokens": usage.get("completion_tokens", 0)})

    def _record(self, usage):
        self.usage["requests"] += 1
        self.usage["prompt_tokens"] += usage.get("prompt_tokens", 0)
        self.usage["completion_tokens"] += usage.get("completion_tokens", 0)
