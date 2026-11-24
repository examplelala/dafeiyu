# Local visualization dependencies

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
