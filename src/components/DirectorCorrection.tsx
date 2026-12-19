import {useState} from "react";
import {RotateCcw} from "lucide-react";

type Fields = Record<string,unknown>;
type Repair = { data: unknown; group: Fields; shots: Fields[] };
type Props = { original:string; value:string; update:(value:string)=>void; error:string };

const shotFields=[
  ["camera","运镜"],["motionVisual","运动描述"],["action","动作"],["expression","表演"],
  ["environment","环境"],["effects","特效"],["sound","声音"],
] as const;

function fields(obj: unknown): obj is Fields {
  return typeof obj==="object" && !!obj && !Array.isArray(obj);
}
function one(obj:unknown){
  return Array.isArray(obj)&&obj.length===1?obj[0]:obj;
}
// JSON.parse normally drops all but the last occurrence of a repeated key.
// Every colon outside a string in valid JSON represents one source field.
// A mismatch means the form would silently discard part of the reply.
function uniqueReply(text:string):unknown{
  let retained=0;
  const parsed:unknown=JSON.parse(text,(_key:string,item:unknown)=>{
    if(fields(item))retained+=Object.keys(item).length;
    return item;
  });
  let quoted=false,source=0;
  for(let i=0;i<text.length;i++){
    if(quoted&&text[i]==="\\"){i++;continue}
    if(text[i]==='"')quoted=!quoted;
    if(!quoted&&text[i]===":")source++;
  }
  return source===retained?parsed:undefined;
}
function parseReply(value:string): Repair | undefined {
  // The server remains authoritative. Only offer a form for a unique, readable group.
  try{
    const data=uniqueReply(value.trim().replace(/^```(?:json)?\s*/i,"").replace(/\s*```$/,""));
    const wrapper=one(data);
    if(!fields(wrapper)||("groups" in wrapper&&"group" in wrapper))return;
    const group=one(wrapper.groups??wrapper.group??wrapper);
    if(!fields(group)||("segments" in group&&"shots" in group))return;
    const segments=group.segments??group.shots;
    const shots=Array.isArray(segments)?segments:[segments];
    if(!shots.length||shots.length>120||!shots.every(fields))return;
    return {data,group,shots};
  }catch{return}
}
function fieldKey(obj:Fields,key:string){
  const alias=key.replace(/[A-Z]/g,c=>"_"+c.toLowerCase());
  return key in obj || !(alias in obj)?key:alias;
}
function read(obj:Fields,key:string){
  const value=obj[fieldKey(obj,key)];
  if(value==null)return "";
  if(Array.isArray(value)&&value.every(v=>typeof v==="string"))return value.join("\n");
  if(typeof value==="string"||typeof value==="number")return String(value);
  return JSON.stringify(value);
}

export function DirectorCorrection({original,value,update,error}:Props) {
  const [advanced,toggle]=useState(false);
  const parsed=parseReply(value);
  const [active,select]=useState(()=>{
    const bad=Number(error.match(/第\s*(\d+)\s*镜/)?.[1]);
    return Number.isInteger(bad)&&bad>0?bad-1:-1;
  });
  function change(index:number,key:string,text:string){
    // Always edit a fresh tree. Untouched fields and unknown provider metadata stay intact.
    const current=parseReply(value);
    if(!current)return;
    const row=index===-1?current.group:current.shots[index];
    if(!row)return;
    row[fieldKey(row,key)]=key==="subjects"?text.split("\n"):text;
    update(JSON.stringify(current.data));
  }
  const chosen=parsed?.shots[active]?active:-1;
  const raw=advanced||!parsed;
  return <div className="bd-correct">
    <div className="bd-row">
      <strong>核对模型回复</strong>
      <button className="button secondary compact" disabled={original===value} onClick={()=>{
        if(confirm("放弃本次修改并恢复模型原回复？")){update(original);toggle(false)}
      }}><RotateCcw size={13}/>恢复原回复</button>
      {(parsed||advanced)&&<button className="button secondary compact" disabled={!parsed} onClick={()=>toggle(!advanced)}>
        {raw?"返回逐镜核对":"查看完整字段"}
      </button>}
    </div>
    <p>只校验这次已返回的内容。原对白和说话人由已确认剧本填入，保存后停在本组。</p>
    {raw?<label>{parsed?"完整回复（JSON）":"回复结构无法逐镜显示，可在下方检查返回内容。"}
        <textarea value={value} rows={12} maxLength={96000} onChange={e=>{toggle(true);update(e.target.value)}}/>
      </label>:<>
      <div className="bd-row">
        <button className="button secondary compact" aria-pressed={chosen===-1} onClick={()=>select(-1)}>本组画面</button>
        {parsed.shots.map((s,i)=><button key={i} className="button secondary compact" aria-pressed={chosen===i} onClick={()=>select(i)}>
          第 {i+1} 镜{shotFields.some(([k])=>k!=="effects"&&!read(s,k).trim())?" · 待核对":""}
        </button>)}
      </div>
      {chosen<0?<div className="bd-correct-grid">
        <label>出镜主体（每行一个）<textarea rows={3} value={read(parsed.group,"subjects")} onChange={e=>change(-1,"subjects",e.target.value)}/></label>
        <label>空间关系<textarea rows={3} value={read(parsed.group,"spatialRelations")} onChange={e=>change(-1,"spatialRelations",e.target.value)}/></label>
        <label>首帧描述<textarea rows={3} value={read(parsed.group,"firstFrameLock")} onChange={e=>change(-1,"firstFrameLock",e.target.value)}/></label>
        <label className="bd-full">视频提示词<textarea aria-label="视频提示词" rows={7} value={read(parsed.group,"videoPrompt")} onChange={e=>change(-1,"videoPrompt",e.target.value)}/></label>
      </div>:<div className="bd-correct-grid" key={chosen}>
        {fieldKey(parsed.shots[chosen],"timeRange") in parsed.shots[chosen]?
          <label>时间范围（秒）<input value={read(parsed.shots[chosen],"timeRange")} onChange={e=>change(chosen,"timeRange",e.target.value)}/></label>:
          (["startSeconds","endSeconds"] as const).map(k=><label key={k}>{k==="startSeconds"?"起始秒数":"结束秒数"}
            <input inputMode="decimal" value={read(parsed.shots[chosen],k)} onChange={e=>change(chosen,k,e.target.value)}/>
          </label>)}
        {shotFields.map(([k,label])=><label key={k}>{label}<textarea rows={2}
          aria-label={"第 "+(chosen+1)+" 镜"+label}
          aria-invalid={k!=="effects"&&!read(parsed.shots[chosen],k).trim()}
          value={read(parsed.shots[chosen],k)} onChange={e=>change(chosen,k,e.target.value)}/></label>)}
      </div>}
    </>}
    <p role="status">{error}</p>
  </div>
}
