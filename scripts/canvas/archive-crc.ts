// ZIP32, as written by both canvas exporters. fflate checks the structure but
// does not compare the CRC of inflated entries with the central directory.
function readCheckedZip(bytes:Uint8Array) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const u16 = (n:number)=>view.getUint16(n,true);
  const u32 = (n:number)=>view.getUint32(n,true);
  const bad = ():never=>{throw new Error("ARCHIVE_INVALID")};
  let end = bytes.length-22;
  for (;end>=0 && end>=bytes.length-65557;end--) {
    if (u32(end)===0x06054b50 && end+22+u16(end+20)===bytes.length) break;
  }
  if (end<0 || end<bytes.length-65557 || u16(end+4) || u16(end+6)) bad();
  const count=u16(end+10);
  let cursor=u32(end+16);
  if (!count || count!==u16(end+8) || cursor+u32(end+12)!==end) bad();
  const checks = new Map<string,{crc:number;size:number}>();
  const entries = unzipSync(bytes,{filter(file){
    const name=file.name;
    if (!name || name==="__proto__" || checks.has(name) || cursor+46>end || u32(cursor)!==0x02014b50) bad();
    if (u16(cursor+8)&1 || u32(cursor+24)!==file.originalSize) bad();
    checks.set(name,{crc:u32(cursor+16),size:file.originalSize});
    cursor+=46+u16(cursor+28)+u16(cursor+30)+u16(cursor+32);
    return true;
  }});
  if (checks.size!==count || cursor!==end) bad();
  const table = new Uint32Array(256);
  for(let n=0;n<256;n++) {
    let word=n;
    for(let bit=0;bit<8;bit++) word=(word>>>1)^((word&1)?0xedb88320:0);
    table[n]=word;
  }
  for(const [name,check] of checks){
    const data=entries[name];
    if (!data || data.length!==check.size) bad();
    let crc=0xffffffff;
    for(let i=0;i<data.length;i++) crc=table[(crc^data[i])&255]^(crc>>>8);
    if (((crc^0xffffffff)>>>0)!==check.crc) bad();
  }
  return entries;
}
