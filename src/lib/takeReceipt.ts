import type {Run} from "./directorCheckpoint";
import type {TakeChange} from "../components/DirectorTakes";
import type {Skill} from "./directorSkills";

// The server can reserialize an adopted group in schema order. Object keys
// may move, while segment order, field presence and values must match exactly.
export function samePayload(a:unknown,b:unknown):boolean{
  if(a===b)return true;
  if(!a||!b||typeof a!=="object"||typeof b!=="object")return false;
  if(Array.isArray(a)||Array.isArray(b)){
    return Array.isArray(a)&&Array.isArray(b)&&a.length===b.length&&a.every((item,i)=>samePayload(item,b[i]));
  }
  const left=Object.entries(a);
  return left.length===Object.keys(b).length&&left.every(([k,v])=>Object.hasOwn(b,k)&&samePayload(v,(b as Record<string,unknown>)[k]));
}

export function sameSkill(a?:Skill,b?:Skill){
  return a===b||!!a&&!!b&&a.id===b.id&&a.version===b.version&&a.name===b.name&&a.builtin===b.builtin;
}

// A lost or ambiguous receipt is never an invitation to charge for another take.
export function checkTakeReceipt(before:Run,after:Run,episode:number,index:number,change:TakeChange){
  const key=episode+"/"+index;
  const previous=before.takes?.[key],next=after.takes?.[key];
  const current=(state:Run)=>state.boards?.find(b=>b.episodeNumber===episode)?.groups.find(g=>g.index===index);
  const original=current(before),chosen=current(after);
  function requireMatch(ok:unknown):asserts ok{
    if(!ok)throw Error("重拍记录与本次操作不符，请重新核对。");
  }
  requireMatch(original&&chosen&&!after.taking&&!after.takingSkill);
  const oldFailure=before.takeFailures?.[key];
  const failed=after.takeFailures?.[key];
  if(change.action==="select-take"){
    requireMatch(previous&&next&&samePayload(failed,oldFailure)&&next.active===change.version&&samePayload(previous.versions,next.versions)
      &&samePayload(chosen,next.versions[change.version-1].group));
    return after;
  }
  requireMatch(samePayload(original,chosen));
  if(failed){
    requireMatch(change.action==="retake"&&!!failed.error&&samePayload(previous,next));
    // After a timeout the server can keep the previous repairable text and its source.
    const retained=!!oldFailure?.text&&failed.text===oldFailure.text
      &&sameSkill(failed.skill,oldFailure.skill)&&failed.note===oldFailure.note;
    requireMatch(retained||sameSkill(failed.skill,change.skill)&&failed.note===change.note.trim());
    return after;
  }
  requireMatch(change.action==="retake"||oldFailure?.text);
  const expected=change.action==="retake"?change.skill:oldFailure?.skill;
  const direction=change.action==="retake"?change.note.trim():oldFailure?.note;
  requireMatch(next&&next.active===(previous?.active??1)&&next.versions.length===(previous?.versions.length??1)+1
    &&samePayload(chosen,next.versions[next.active-1].group)
    &&(!previous||samePayload(previous.versions,next.versions.slice(0,-1))));
  const added=next.versions.at(-1)?.group;
  requireMatch(added&&next.versions.at(-1)?.note===direction
    &&Array.isArray(added.segments)&&added.segments.length>0&&added.durationSeconds===original.durationSeconds
    &&added.index===index&&added.sceneIndex===original.sceneIndex
    &&added.startSeconds===original.startSeconds&&added.endSeconds===original.endSeconds
    &&typeof added.videoPrompt==="string"&&added.videoPrompt.trim()&&sameSkill(added.takeSkill,expected));
  return after;
}
