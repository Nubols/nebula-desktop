# Third-party notices

The root MIT license covers Nebula's own Desktop source. Third-party components
retain their own licenses and notices.

- The pinned **Nebula Agent** archive carries its MIT license, third-party
  notices and individual license files. The controlled Linux builder verifies
  their checksums and includes them in every package under
  `runtime/notices/nebula-agent/`.
- The compiled **Nebula runtime UI** package carries its MIT license,
  third-party notices, font licenses and provider-icon provenance. Preserve
  these files when bundling its compiled code and assets.
- JavaScript dependencies are pinned by `bun.lock`; Rust dependencies are
  pinned by `src-tauri/Cargo.lock`. Their upstream packages supply the respective
  license texts. Tauri, its plugins, GTK/WebKit and the system libraries have
  their own terms; the Desktop MIT license does not replace them.

Before distributing installers, inventory the actual bundled components and
preserve their notices. Runtime dependencies linked from the system and libraries
copied into an AppImage have different distribution contents; use the exact
package contents and packaging package list rather than assuming the source
lockfiles describe every shipped library. Release qualification and licensing
review are both required before public distribution.
