import {useState} from "react";
import "./directorBrief.css";

const limit=600;

function NoteLines({note,value,update}:{note:string;value:string;update:(text:string)=>void}){
  const lines=Array.from(new Set(note.split(/\r?\n/).map(s=>s.trim()).filter(Boolean)));
  const current=value.split("\n").map(s=>s.trim());
  return <div className="bd-brief-lines">
    <p>点选要加入的行。只复制到下方输入框，原备注保持不变。超出长度的内容可自行摘录。</p>
    <ul>
      {lines.map((line,index)=>{
        const added=current.includes(line);
        const combined=value.trimEnd()+(value.trim()?"\n":"")+line;
        const overflow=combined.length>limit;
        return <li key={index}>
          <span>{line}</span>
          <button type="button" className="button compact secondary" disabled={added||overflow}
            aria-label={"加入第 "+(index+1)+" 行备注"} onClick={()=>update(combined)}>
            {added?"已加入":overflow?"超出长度":"加入"}
          </button>
        </li>
      })}
    </ul>
  </div>;
}

export function DirectorBrief({note,value,update}:{note?:string;value:string;update:(text:string)=>void}){
  const [show,reveal]=useState(false);
  return <details className="bd-brief" data-board-setup="brief">
    <summary>本批导演要求 <span>{value.trim()?"已填写 · "+value.length+" 字":"可选"}</span></summary>
    <div>
      <p>适用于本批每组，含续做和重拍。确认生成后随剧本和所选 Skill 发给文本模型，不能改变原剧情、台词或时长。请勿填写密钥。</p>
      {note?.trim()&&<>
        <button type="button" className="button secondary compact" aria-expanded={show}
          onClick={()=>reveal(!show)}>{show?"收起备注":"从本步导演备注选取"}</button>
        {show&&<NoteLines note={note} value={value} update={update}/>}
      </>}
      <textarea aria-label="本批导演要求" rows={3} maxLength={limit} autoComplete="off" value={value}
        placeholder="例如，窗边用冷色侧光。对话时多留半拍给听者，情绪变化时再推近。"
        onChange={e=>update(e.target.value)}/>
      <div className="bd-brief-foot">
        <span>{value.length}/{limit} · 仅输入框内的文字会作为本批要求</span>
        {value&&<button type="button" className="text-action" onClick={()=>{if(confirm("移除本批导演要求？原备注不受影响。"))update("")}}>移除要求</button>}
      </div>
    </div>
  </details>;
}

export function BoundBrief({value,preview=false}:{value?:string;preview?:boolean}){
  if(!value)return null;
  return preview?<section className="bd-bound-brief" aria-label="确认本批导演要求">
    <strong>本批导演要求 · 确认后将随每组发送给文本模型</strong>
    <pre>{value}</pre>
    <p>开始后本批要求固定，续做和重拍沿用。编辑要求后请重新预估。</p>
  </section>:<details className="bd-bound-brief">
    <summary>查看本批导演要求 · 已锁定</summary>
    <pre>{value}</pre>
    <p>本批续做和重拍都会发给文本模型。结束本批后，新批次默认留空。</p>
  </details>;
}
