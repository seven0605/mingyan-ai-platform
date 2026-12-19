export type Skill = {id:string; name:string; version:string; builtin:boolean};
export type SkillDraft = {name:string; files:Record<string,string>};
export const skillPath="/api/director-skills";

export async function readSkillFiles(files:File[]):Promise<SkillDraft>{
  if(!files.length || files.length>32 || files.reduce((n,f)=>n+f.size,0)>48*1024)
    throw Error("最多 32 个文件，总计 48 KiB。请精简后导入。");
  const texts:Record<string,string>={};
  const seen=new Set<string>();
  for(const file of files){
    const path=file.webkitRelativePath?.split("/").slice(1).join("/")||file.name;
    if(!/\.(md|txt)$/i.test(path)||path.split("/").some(x=>!x||x.startsWith(".")))
      throw Error("请选择仅含 .md 和 .txt 的文件或文件夹，请移除脚本和隐藏文件。");
    const key=path.normalize("NFC").toLowerCase();
    if(seen.has(key))throw Error("存在重名文件。请改名或导入保留子目录的文件夹。");
    seen.add(key);
    let text="";
    try{text=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()).trim()}
    catch{throw Error("请使用 UTF-8 编码的文本文件")}
    if(!text||text.includes("\0"))throw Error("文件为空或含二进制数据");
    texts[path]=text;
  }
  return {name:files[0].webkitRelativePath?.split("/")[0]||files[0].name.replace(/\.[^.]+$/,""),files:texts};
}

// Mirror the backend's SKILL.md-first, Unicode code point order.
export function orderedFiles(files:Record<string,string>){
  return Object.entries(files).sort(([a],[b])=>{
    const first=Number(b.toLowerCase()==="skill.md")-Number(a.toLowerCase()==="skill.md");
    if(first)return first;
    const left=Array.from(a),right=Array.from(b);
    for(let i=0;i<Math.min(left.length,right.length);i++){
      const diff=left[i].codePointAt(0)!-right[i].codePointAt(0)!;
      if(diff)return diff;
    }
    return left.length-right.length;
  });
}
