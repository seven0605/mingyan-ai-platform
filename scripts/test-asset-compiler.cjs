// Exercise real frontend compilation without a browser, for cross-language parity tests.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),ts=require('typescript');
const root=path.resolve(__dirname,'..'),cache={};
function load(name){
 if(cache[name])return cache[name];
 const module={exports:{}};
 const source=fs.readFileSync(path.join(root,'src/lib',name+'.ts'),'utf8');
 const code=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,esModuleInterop:true,target:ts.ScriptTarget.ES2022}}).outputText;
 vm.runInNewContext(code,{module,exports:module.exports,require:(id)=>{
   if(id==='./assetStandards')return load('assetStandards');
   if(id==='./assetCardTemplates.json')return JSON.parse(fs.readFileSync(path.join(root,'src/lib/assetCardTemplates.json'),'utf8'));
   throw new Error('Unexpected dependency '+id);
 }});
 return cache[name]=module.exports;
}
const compiler=load('assetPromptCompiler'),standards=load('assetStandards');
const cases=JSON.parse(fs.readFileSync(0,'utf8'));
process.stdout.write(JSON.stringify(cases.map(({item,standard})=>({
 prompt:compiler.compileAssetPrompt(item,standard).prompt,
 ratio:standards.assetAspectRatio(standard.visualStandard,item.kind,item.name,item.visualAnchor),
 signature:standards.assetStandardSignature(standard),
}))));
