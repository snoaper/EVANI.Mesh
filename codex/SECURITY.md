# Security and privacy

Evani Mesh runs a loopback service for one local user. Treat the computer and its other local processes as trusted. The service is not designed for shared hosting. Do not bind it to a public interface, forward the port or expose the data directory through a file server.

- The viewer stores assets locally. The server validates the host and request origin, requires a custom header for mutations, has no cross-origin API allowance and uses a separate shutdown secret. The browser cannot supply arbitrary filesystem paths or configure executable locations.
- Text and motion requests are stored in the user's local data directory. A Codex draft is pre-filled for review. The handoff sends no prompt by itself. Using Codex shares the submitted request with the selected Codex service under the user's account settings. The local service never reads Codex credentials.
- The stdio tools can receive explicit local input paths and copy completed outputs to new names. They do not expose an arbitrary shell. The runtime installer is a separate CLI operation.
- GPU setup and environment preparation need a network connection. The GGUF generation command consumes local weights. An existing worker is executable code from your own checkout. Only configure trusted installations, Blender executables and motion libraries.
- GLB processing invokes native parsers. Use assets from trusted sources, keep dependencies current and inspect generated HTML before distributing it. The in-app HTML preview is sandboxed. Imported files are copied, not edited in place.
- Jobs, local paths and technical logs remain in the data directory described in the [workflow guide](docs/workflows.md). Never commit its contents. Redact personal paths and never post credentials, private images or server metadata in public issues.

Report security problems privately to the repository maintainers using the GitHub Security tab if enabled. Include the version, platform and a minimal non-sensitive reproducer.
