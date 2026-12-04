# Scoped Kingdom MCP connector

This first vertical slice is a local stdio MCP adapter (2025-11-25 compatibility target). It does not open a network port, expose the owner token to a client, connect to ChatGPT's side tab, or establish remote desktop enrollment. The old internal MCPToolCall class remains unchanged; it is not advertised as a protocol transport.

Launch on the Kingdom host as the owner, using an explicit numeric loopback API endpoint and the existing private owner-token file:
```sh
export KINGDOM_CONNECTOR_URL=http://127.0.0.1:8000
export KINGDOM_CONNECTOR_TOKEN_FILE=/path/to/private/owner-token
python -m backend.integrations.scoped_mcp
```
Use an MCP client that launches the command over stdio. No credentials in arguments, chat, public repositories or URL. File must be private and owned by the launching user on POSIX. Windows launch is rejected until ACL verification and a suitable local identity boundary are implemented.

Default tools read actual runtime state and an exact task status, without prompts, arbitrary output or file content. Mutation admission is disabled, including the previous workspace-list opt-in. Existing owner credentials are not a scoped external principal. No shell, arbitrary code, file writes, approval decisions, actor selection, remote target selection, or browser actions are exposed.

Centipede can inspect the owner-authenticated GET /integrations/mcp/contract route. It describes compiled capabilities, not live client pairing or successful execution. Missing or old endpoints mean unavailable.

## Remaining integration gates
- Use maintained SDK interoperability and protocol conformance tests, including modern protocol support. This narrow legacy adapter is not certified.
- Separate scoped external principal, OAuth authorization with audience validation, explicit scopes, revocation, TLS, replay and rate limits, per-client task access and audit before remote ChatGPT connector exposure. The local adapter uses the owner's local credential internally and is not a remote gateway.
- Existing desktop observe/input tools must be routed only to enrolled signed worker identities, bound to exact window/tab and fresh observation, with foreground/URL revalidation, per-action owner review and independent receipt; never expose passwords or arbitrary browser evaluation. Existing ChatGPT side-tab access requires explicit client support or a local browser agent with consent, not merely an MCP URL.
- Bind terminal and file operations to constrained workspaces, sandboxed execution, fixed recipes, time/resource limits and verified receipts.
- DT1, Laptop 1 and Laptop 2 enrollment, revocation and cross-device negative tests; explicit user-selected target.
- Native Centipede connection/permission/health UI and keyboard-free operation. Remote gateway must not expose Docker socket or privileged shell.
- Install only after candidate tests, live test against exact Kingdom revision and owner authorization. Do not replace current DT1 runtime during ongoing commissioning.

## Mandatory security release gate

Assume stolen client tokens, compromised agents, malicious web pages, forged devices and hostile LAN peers. Deny by default. No public listener or forwarded owner token. External clients must use separately scoped revocable identities, with short-lived audience-bound credentials, replay protection and rate limits. Mutations require exact owner-reviewed action, target, parameters and expiry, independently of autonomy level. Never let an AI or browser content grant permissions, approve its own actions or expand scope. Bind worker RPC to enrolled device key, session, nonce and lease; revalidate authorization and window/tab identity at execution; revoke and quarantine immediately. Sandbox tools with least privilege and network/filesystem restrictions. Do not expose raw credentials, clipboard, password inputs, sensitive screenshots, unrestricted shell or Docker socket. Bound requests and outputs; audit decisions without secrets. Kill switch must terminate queued/active work safely. Verify actual outcomes and recovery. Block release on missing or failed negative tests, including token theft, replay, identity substitution, cross-device access, origin rebinding, prompt injection, stale observations, revoked sessions, privilege escalation, race conditions and compromised-node containment. No claim of attack-proof software. Require independent review and live test evidence before remote access. This applies to every completion loop and future connector change.
