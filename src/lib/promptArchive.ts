// A small STORE-only ZIP writer for the local TXT export. Use numeric member
// names exclusively. Titles and other input text belong inside the index.
const crcTable=Uint32Array.from({length:256},(_,i)=>{
  let c=i;
  for(let bit=0;bit<8;bit++)c=(c>>>1)^((c&1)?0xedb88320:0);
  return c;
});

function crc32(bytes:Uint8Array){
  let c=0xffffffff;
  for(const value of bytes)c=(c>>>8)^crcTable[(c^value)&255];
  return (c^0xffffffff)>>>0;
}

export type PromptMember={name:string;text:string};

export function promptArchive(files:PromptMember[]){
  const oversized="文件过大，请分几次导出。";
  if(files.length>=0xffff)throw Error(oversized);
  const encoder=new TextEncoder();
  const names=new Set<string>();
  const body:BlobPart[]=[],directory:BlobPart[]=[];
  let offset=0,size=0;
  const now=new Date();
  const date=(now.getFullYear()-1980)<<9|(now.getMonth()+1)<<5|now.getDate();
  const time=now.getHours()<<11|now.getMinutes()<<5|now.getSeconds()>>1;
  for(const {name,text} of files){
    if(names.has(name)||!(/^(清单|E[0-9]+\/E[0-9]+-G[0-9]+)\.txt$/.test(name)))throw Error("分组文件名无效或重复。");
    names.add(name);
    const path=encoder.encode(name);
    const content=encoder.encode(text);
    // Local record, including the fixed fields shared with the central directory.
    const record=new DataView(new ArrayBuffer(30));
    record.setUint32(0,0x04034b50,true);
    record.setUint16(4,20,true);
    record.setUint16(6,0x800,true); // UTF-8 names
    record.setUint16(10,time,true);
    record.setUint16(12,date,true);
    record.setUint32(14,crc32(content),true);
    record.setUint32(18,content.length,true);
    record.setUint32(22,content.length,true);
    record.setUint16(26,path.length,true);
    body.push(record,path,content);
    const entry=new DataView(new ArrayBuffer(46));
    entry.setUint32(0,0x02014b50,true);
    entry.setUint16(4,20,true);
    new Uint8Array(entry.buffer,6,26).set(new Uint8Array(record.buffer,4));
    entry.setUint32(42,offset,true);
    directory.push(entry,path);
    offset+=record.byteLength+path.length+content.length;
    size+=entry.byteLength+path.length;
    if(offset+size+22>=0xffffffff)throw Error(oversized);
  }
  const end=new DataView(new ArrayBuffer(22));
  end.setUint32(0,0x06054b50,true);
  end.setUint16(8,files.length,true);
  end.setUint16(10,files.length,true);
  end.setUint32(12,size,true);
  end.setUint32(16,offset,true);
  return new Blob([...body,...directory,end],{type:"application/zip"});
}
