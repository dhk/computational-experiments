# Public source registry

Prior-art synthesis, 2026-12-11; evidence is documentation/release/advisory review, not executed tests. Recheck exact current versions and normative spec at implementation.

- [MCP authorization specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) and [transports](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports): candidate protocol revision; verify client compatibility.
- [RFC 9728](https://www.rfc-editor.org/rfc/rfc9728): protected resource metadata.
- [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707): resource indicators.
- [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700): OAuth security BCP.
- [RFC 8414](https://www.rfc-editor.org/rfc/rfc8414): authorization server metadata and issuer validation.
- [Official Python SDK releases](https://github.com/modelcontextprotocol/python-sdk/releases), [authorization docs](https://py.sdk.modelcontextprotocol.io/run/authorization/), [license at candidate v2.3.0](https://github.com/modelcontextprotocol/python-sdk/blob/v2.3.0/LICENSE): verify selected release and hash before locking.
- [SDK audience validation advisory](https://github.com/advisories/GHSA-w4fh-qvv9-3v23): review patched versions and explicit resource validation configuration before real-token integration.
- [TypeScript SDK](https://github.com/modelcontextprotocol/typescript-sdk): alternative, not selected; verify current package compatibility and license if considered.
- [FastMCP](https://github.com/PrefectHQ/fastmcp): alternative framework; compare dependency surface and security defaults.
- [AWS multi-tenant MCP sample](https://github.com/aws-samples/sample-multi-tenant-saas-mcp-server): design example, not proof of tested behavior.

The research recommendation is conditional. Public references only; private research records remain in the private coordination system.
