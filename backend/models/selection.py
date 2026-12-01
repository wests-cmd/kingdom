"""Automatic placement uses configured requirements and live server evidence."""
import asyncio

import httpx

class ModelSelectionError(ValueError):
    """Safe configuration diagnostic; never includes endpoint credentials."""

from backend.models.profiles import model_tls_context, validate_model_profile_transport
from backend.models.planner_routing import automatic_hosting_allowed


def automatic_profile_eligible(profile, *, characters=0, images=False, tools=False):
    """Shared static eligibility for automatic and named-pool routing."""
    return (
        not profile.get('disabled', False)
        and profile.get('auto_select', True) is True
        and automatic_hosting_allowed(profile)
        and (not images or profile.get('vision') is True)
        and (not tools or profile.get('supports_tools') is True)
        and characters <= profile.get('context_characters', 24000)
    )


async def availability(profile):
    """Check installation without inference; do not infer capabilities from names."""
    headers = {'Authorization': 'Bearer ' + profile['api_key']} if profile.get('api_key') else {}
    path = '/api/tags' if profile['provider'] == 'ollama' else '/models'
    try:
        endpoint = validate_model_profile_transport(profile)
        async with httpx.AsyncClient(timeout=3, follow_redirects=False, trust_env=False, verify=model_tls_context(profile)) as client:
            response = await client.get(endpoint + path, headers=headers)
            response.raise_for_status()
            payload = response.json()
        names = {item.get('name') or item.get('model') for item in payload.get('models', [])} if profile['provider'] == 'ollama' else {item.get('id') for item in payload.get('data', [])}
        return {'available': profile['model'] in names, 'retryable': False}
    except httpx.HTTPStatusError as error:
        return {'available':False,'retryable':error.response.status_code in {402,408,429,500,502,503,504}}
    except httpx.TransportError as error:
        import ssl
        cause=error
        for _ in range(6):
            if isinstance(cause,ssl.SSLCertVerificationError):
                return {'available':False,'retryable':False}
            cause=getattr(cause,'__cause__',None)
        return {'available':False,'retryable':True}
    except (ValueError, TypeError, AttributeError):
        return {'available':False,'retryable':False}


async def available(profile):
    return (await availability(profile))['available']


async def eligible_profiles(profiles, *, characters=0, images=False, tools=False):
    candidates = [p for p in profiles if automatic_profile_eligible(
        p, characters=characters, images=images, tools=tools)]
    # Bound total probing concurrency even for a large saved catalogue.
    semaphore = asyncio.Semaphore(4)
    async def probe(profile):
        async with semaphore:
            return await available(profile)
    ready = await asyncio.gather(*(probe(p) for p in candidates))
    return [p for p, ok in zip(candidates, ready) if ok]


def selection_reason(profile):
    return {'mode': 'auto', 'profile': profile['id'],
            'reason': 'Installed model confirmed by live server model list; configured request requirements fit; loopback local models are eligible by default, remote cloud requires explicit Cloud consent, and remote self-hosted endpoints require authenticated paired-device binding before automatic routing.',
            'capability_basis': 'Owner-configured capabilities; no model quality or capability inferred from its name.'}
