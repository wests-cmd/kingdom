# Scoped Kingdom MCP connector

This first vertical slice is a local stdio MCP adapter (2025-11-25 compatibility target). It does not open a network port, expose the owner token to a client, connect to ChatGPT's side tab, or establish remote desktop enrollment. The old internal MCPToolCall class remains unchanged; it is not advertised as a protocol transport.

Launch on the Kingdom host as the owner, using an explicit numeric loopback API endpoint and the existing private owner-token file:
```sh
export KINGDOM_CONNECTOR_URL=http://127.0.0.1:8000
export KINGDOM_CONNECTOR_TOKEN_FILE=/path/to/private/owner-token
python -m backend.integrations.scoped_mcp
```
Use an MCP client that launches the command over stdio. No credentials in arguments, chat, public repositories or URL. File must be private and owned by the launching user on POSIX. On Windows use owner-only ACLs; this adapter does not verify Windows ACLs yet.

Default tools read actual runtime state and an exact task status, without prompts, arbitrary output or file content. Optional `KINGDOM_CONNECTOR_WORKSPACE_LIST=1` enables a fixed workspace-root list task through existing owner admission with a durable idempotency key. It inherits Kingdom's current authorization policy; it is not a promise of individual human approval at every policy level. A queued task is not execution evidence. No shell, arbitrary code, file writes, approval decisions, actor selection, remote target selection, or browser actions are exposed.

Centipede can inspect the owner-authenticated GET /integrations/mcp/contract route. It describes compiled capabilities, not live client pairing or successful execution. Missing or old endpoints mean unavailable.

## Remaining integration gates
- Use maintained SDK interoperability and protocol conformance tests, including modern protocol support. This narrow legacy adapter is not certified.
- Separate scoped external principal, OAuth authorization with audience validation, explicit scopes, revocation, TLS, replay and rate limits, per-client task access and audit before remote ChatGPT connector exposure. The local adapter uses the owner's local credential internally and is not a remote gateway.
- Existing desktop observe/input tools must be routed only to enrolled signed worker identities, bound to exact window/tab and fresh observation, with foreground/URL revalidation, per-action owner review and independent receipt; never expose passwords or arbitrary browser evaluation. Existing ChatGPT side-tab access requires explicit client support or a local browser agent with consent, not merely an MCP URL.
- Bind terminal and file operations to constrained workspaces, sandboxed execution, fixed recipes, time/resource limits and verified receipts.
- DT1, Laptop 1 and Laptop 2 enrollment, revocation and cross-device negative tests; explicit user-selected target.
- Native Centipede connection/permission/health UI and keyboard-free operation. Remote gateway must not expose Docker socket or privileged shell.
- Install only after candidate tests, live test against exact Kingdom revision and owner authorization. Do not replace current DT1 runtime during ongoing commissioning.
