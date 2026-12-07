import fs from 'node:fs';
import crypto from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
const root=path.dirname(fileURLToPath(import.meta.url));
const output=path.resolve(process.argv[2]??'');
if(!process.argv[2])throw Error('Usage: node examples/manufacturing/build.mjs OUTPUT_DIRECTORY');
if(fs.existsSync(output))throw Error('Output directory already exists');
fs.mkdirSync(output,{recursive:true});
for(const file of ['LICENSE','NOTICE'])fs.copyFileSync(path.resolve(root,'../..',file),path.join(output,file));
for(const file of ['generate.py','reference.py','install.mjs','sample.node-test.mjs','lib','assets'])fs.cpSync(path.join(root,file),path.join(output,file),{recursive:true});
fs.copyFileSync(path.resolve(root,'../../skills/zh/ontoplato-report/scripts/ooxml.py'),path.join(output,'assets/ooxml.py'));
for(const lang of ['zh','en'])fs.cpSync(path.resolve(root,`../../skills/${lang}/ontoplato-demo`),path.join(output,`skills/${lang}/ontoplato-demo`),{recursive:true});
function run(program,args){const r=spawnSync(program,args,{stdio:'inherit'});if(r.status!==0)throw Error(`${program} failed`);}
run('python3',[path.join(output,'generate.py'),'--output',path.join(output,'data')]);
run('python3',[path.join(output,'reference.py'),'--data',path.join(output,'data'),'--output',path.join(output,'reference')]);
for(const lang of ['zh','en'])fs.cpSync(path.resolve(root,`../../docs/${lang}`),path.join(output,`docs/${lang}`),{recursive:true});
fs.cpSync(path.resolve(root,'../../docs/assets'),path.join(output,'docs/assets'),{recursive:true});
const entries=[];
function scan(dir){for(const entry of fs.readdirSync(dir,{withFileTypes:true})){const file=path.join(dir,entry.name);if(entry.isDirectory())scan(file);else entries.push({path:path.relative(output,file).split(path.sep).join('/'),sha256:crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex')});}}
scan(output);
fs.writeFileSync(path.join(output,'manifest.json'),JSON.stringify({version:1,files:entries},null,2));
console.log(`Built sample at ${output}; manifest.json records SHA-256 file hashes.`);
