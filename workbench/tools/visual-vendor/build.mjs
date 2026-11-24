import {buildSync} from 'esbuild';
import {copyFileSync, mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const here=dirname(fileURLToPath(import.meta.url)),out=fileURLToPath(new URL('../../static/vendor/',import.meta.url));
const require=createRequire(import.meta.url);
mkdirSync(out,{recursive:true});
buildSync({stdin:{contents:"import mermaid from 'mermaid'; window.DafeiyuMermaid = mermaid;",resolveDir:here,sourcefile:'mermaid-entry.mjs'},bundle:true,format:'iife',target:'es2022',minify:true,legalComments:'eof',outfile:join(out,'mermaid-12.3.0.min.js')});
for(const pkg of ['mermaid','echarts']){
 const dir=dirname(require.resolve(pkg+'/package.json'));
 copyFileSync(join(dir,'LICENSE'),join(out,pkg+'.LICENSE'));
 if(pkg==='echarts'){
  copyFileSync(join(dir,'dist/echarts.min.js'),join(out,'echarts-6.1.0.min.js'));
  copyFileSync(join(dir,'NOTICE'),join(out,'echarts.NOTICE'));
 }
}
// Mermaid's bundle keeps dependency license comments at EOF. Keep its source license too.
writeFileSync(join(out,'README.md'),readFileSync(new URL('VENDOR.md',import.meta.url)));
