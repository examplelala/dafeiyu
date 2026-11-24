# Local visualization dependencies

The file preview uses PDF.js 6.5.438 (Apache-2.0) from the official `pdfjs-dist`
release. It loads only inside the PDF preview frame. The local runtime includes
the worker, CMaps, standard fonts and their licenses; no CDN or document upload is
used. Evaluation and WebAssembly are disabled in the viewer. Rebuild with
`npm pack pdfjs-dist@6.5.438 --ignore-scripts` followed by
`python workbench/tools/build-pdf-vendor.py /path/to/pdfjs-dist-6.5.438.tgz`.
The build script verifies the pinned SHA-512 release integrity before copying.

Used by the isolated chat diagram/chart runtime, loaded only for actual visuals.

- Mermaid 12.3.0, MIT, https://github.com/mermaid-js/mermaid
- Apache ECharts 6.1.0, Apache-2.0, https://github.com/apache/echarts
- Build tool: esbuild 0.25.12. Full dependency resolution is locked in
  `workbench/tools/visual-vendor/package-lock.json`.

Rebuild from the repository root:

```sh
npm ci --prefix workbench/tools/visual-vendor --ignore-scripts --no-audit --no-fund
npm run --prefix workbench/tools/visual-vendor build
```

The optional platform esbuild package must be installed. Output is committed in
`workbench/static/vendor/`; production does not require npm, Node, or a CDN.
Mermaid is bundled as a single classic IIFE, including dynamic diagram modules;
no module loading or network access is needed inside the sandbox. The bundle
retains dependency copyright/license comments. License and ECharts notice files
are distributed alongside the output.

Application code never accepts executable ECharts options. Diagrams and charts
run under a separate CSP without network or same-origin access. A version bump
must update the runtime filename, renderer version, build inputs and lockfile,
then pass `test_chat_visuals.py` and `chat_visuals_ui.cjs` again.
