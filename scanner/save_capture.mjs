// Save connector JSON received on stdin without putting it in shell arguments.
import {writeFile} from 'node:fs/promises';
import path from 'node:path';
const target=path.resolve(process.argv[2]??'');
const allowed=path.resolve('data/raw')+path.sep;
if(!target.startsWith(allowed)||!target.endsWith('.json'))throw new Error('Output must be a new JSON file in data/raw');
let input='';
if(process.stdin.isTTY)process.stdin.setRawMode(true);
process.stdin.setEncoding('utf8');
console.log('Ready for capture JSON on stdin (input hidden).');
process.stdin.on('data',async chunk=>{
  input+=chunk;
  if(input.includes('\u0003'))process.exit(130);
  if(input.includes('\r')||input.includes('\n')){
    process.stdin.pause();if(process.stdin.isTTY)process.stdin.setRawMode(false);
    const parsed=JSON.parse(input.trim());
    await writeFile(target,JSON.stringify(parsed),{encoding:'utf8',flag:'wx'});
    console.log(JSON.stringify({saved:target,bytes:Buffer.byteLength(input)}));
    process.exit(0);
  }
});
