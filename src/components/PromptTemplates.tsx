import { ArrowLeft, CheckCircle2, FileText } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { getH3PromptTemplate } from "../lib/api";
import type { H3PromptTemplate } from "../types";
import assetTemplate from "../lib/assetCardTemplates.json";

export function PromptTemplates({ onBack }: { onBack: () => void }) {
  const [template, setTemplate] = useState<H3PromptTemplate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const original = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    let active = true;
    void getH3PromptTemplate().then((value) => { if (active) setTemplate(value); })
      .catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : "模板读取失败"); });
    return () => { active = false; };
  }, []);
  return <main className="h3-template-page">
    <button className="source-back" type="button" onClick={onBack}><ArrowLeft size={16} />返回创作空间</button>
    <header><h1>提示词模板</h1><p>查看当前生图与视频使用的创作规则。</p></header>
    <section className="h3-template-card" aria-label="当前生图资产卡模板">
      <div className="h3-template-title"><h2><FileText size={20} />{assetTemplate.name}</h2><span className="h3-template-enabled"><CheckCircle2 size={16} />生图已启用</span></div>
      <p>来源：{assetTemplate.sourceFilename}</p>
      <div className="h3-template-rules"><span>人物：45%头像＋55%无头身体</span><span>场景：16:9 单图 · 45° · 28mm平视</span><span>道具：单图 · 按外形选画幅</span></div>
      <p>手动编译与一键制作共用本模板。新编译时使用，已有图片与生成记录保留；不会自动重绘。</p>
      <details><summary>查看三类生图规则</summary>
        {(["character", "scene", "prop"] as const).map((kind) => <pre key={kind} style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{assetTemplate.templates[kind]}</pre>)}
      </details>
    </section>
    {error ? <p role="alert">{error}</p> : !template ? <p role="status">正在读取模板…</p> : <>
      <section className="h3-template-card" aria-label="当前真人视频模板">
        <div className="h3-template-title"><h2><FileText size={20} />{template.name}</h2><span className="h3-template-enabled"><CheckCircle2 size={16} />已启用</span></div>
        <p>来源：{template.sourceFilename} · {template.source}</p>
        <p>用于真人写实项目的H3视频提示词。下一次新编译自动使用；已有成片和保存的提示词保留。</p>
        <div className="h3-template-rules"><span>按动作与对白决定切镜</span><span>简单动作可用连续镜头</span><span>原句绑定镜头与说话人</span><span>持有与接触状态连续</span></div>
        <p className="h3-template-scope">本模板不改变动画项目的画风。模板启用不自动启动生成。</p>
      </section>
      <section className="h3-template-card" aria-label="用户模板原文">
        <div className="h3-template-title"><h2>模板原文</h2><button className="button secondary compact" type="button" onClick={() => { original.current?.focus(); original.current?.select(); }}>选中原文</button></div>
        <p>保留你提供的原文，便于核对和复制；实际执行采用上方修订规则，原文中的固定切镜要求已被覆盖。</p>
        <textarea ref={original} className="h3-template-original" aria-label="真人H3模板原文" readOnly value={template.content} spellCheck={false} />
      </section>
    </>}
  </main>;
}
