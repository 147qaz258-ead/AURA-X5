import { build } from 'esbuild';
import { readFile,writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
const root=new URL('../ui_web/',import.meta.url);
const read=path=>readFile(new URL(path,root),'utf8');
const result=await build({
  entryPoints:[fileURLToPath(new URL('scenes.js',root))],
  bundle:true,format:'iife',minify:true,write:false,
  plugins:[{name:'offline-preview',setup(builder) {
    builder.onLoad({filter:/scenes\.js$/},async args=>({
      contents:(await read('scenes.js')).replace("new URLSearchParams(location.search).has('demo')",'true'),
      resolveDir:fileURLToPath(root)
    }));
  }}]
});
const css=(await read('scenes.css'))+(await read('orbit.css'));
const js=result.outputFiles[0].text.replaceAll('</script','<\\/script');
let html=(await read('index.html')).replace(/<link rel="stylesheet"[\s\S]*?<\/script>/,()=>'<style>'+css+'</style>')
  .replace('</body>',()=>'<script>'+js+'</script></body>');
for (const name of ['orbit','poses','pilot','ink','ink-mini']) {
  const path='assets/scenes/'+name+'.webp';
  html=html.replaceAll(path,'data:image/webp;base64,'+(await readFile(new URL(path,root))).toString('base64'));
}
const license=await read('three-LICENSE.txt');
html=html.replace('</html>',()=>'<!-- '+license+' -->\n</html>');
await writeFile(process.argv[2] || 'preview.html',html);
