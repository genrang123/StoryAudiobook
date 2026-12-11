import { build } from 'esbuild';
import { copyFile, mkdir } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const root = new URL('../../', import.meta.url);
const assets = new URL('src/story_audiobook/web/static/', root);
const out = new URL('docs/landing/sakuga/', root);
await mkdir(out, { recursive: true });
await build({
  entryPoints: [fileURLToPath(new URL('frontend/landing-controls.js', root))],
  outfile: fileURLToPath(new URL('controls.js', out)),
  bundle: true,
  minify: true,
  format: 'iife',
  define: { 'process.env.NODE_ENV': '"production"' },
  legalComments: 'linked',
});
for (const [source, dest] of [
  ['components/sakuga-controls.css', 'controls.css'],
  ['components/sakuga-tokens.css', 'tokens.css'],
  ['fonts/nunito-wght-normal.woff2', 'nunito.woff2'],
  ['fonts/nunito.OFL.txt', 'nunito.OFL.txt'],
  ['sakuga-fx.LICENSE.txt', 'sakuga.LICENSE.txt'],
]) {
  await copyFile(new URL(source, assets), new URL(dest, out));
}
await copyFile(new URL('node_modules/react/LICENSE', root), new URL('react.LICENSE.txt', out));
