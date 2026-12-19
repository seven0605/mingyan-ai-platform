import {
  CheckCircle2,
  CloudCog,
  Eye,
  EyeOff,
  FileText,
  Image,
  KeyRound,
  LockKeyhole,
  Server,
  Upload,
  Video,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  saveComfyUIVideoSettings,
  saveImageModelSettings,
  filmCatalog, type FilmProfile, saveTextModelSettings,
  saveVideoBackend,
  saveVideoModelSettings,
  testComfyUIVideoConnection,
  testImageModelConnection,
  testTextModelConnection,
  testVideoModelConnection,
} from "../lib/api";
import type {
  ComfyUIVideoSettings,
  ImageModelSettings,
  TextModelConnection,
  TextModelSettings,
  VideoModelSettings,
  VideoBackendSettings,
} from "../types";

interface ApiSettingsProps {
  textSettings: TextModelSettings | null;
  imageSettings: ImageModelSettings | null;
  videoSettings: VideoModelSettings | null;
  comfyUIVideoSettings: ComfyUIVideoSettings | null;
  videoBackendSettings: VideoBackendSettings | null;
  loadError: string | null;
  onTextSettingsChange: (settings: TextModelSettings) => void;
  onImageSettingsChange: (settings: ImageModelSettings) => void;
  onVideoSettingsChange: (settings: VideoModelSettings) => void;
  onComfyUIVideoSettingsChange: (settings: ComfyUIVideoSettings) => void;
  onVideoBackendSettingsChange: (settings: VideoBackendSettings) => void;
}

type SettingsTab = "text" | "image" | "video";

export function ApiSettings({
  textSettings,
  imageSettings,
  videoSettings,
  comfyUIVideoSettings,
  videoBackendSettings,
  loadError,
  onTextSettingsChange,
  onImageSettingsChange,
  onVideoSettingsChange,
  onComfyUIVideoSettingsChange,
  onVideoBackendSettingsChange,
}: ApiSettingsProps) {
  const [profiles, setProfiles] = useState<FilmProfile[]>([]);
  useEffect(() => { void filmCatalog().then(data => setProfiles(data.models)).catch(() => setProfiles([])); }, []);
  const [activeTab, setActiveTab] = useState<SettingsTab>(() => window.location.hash === "#api-video" ? "video" : "image");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [concurrency, setConcurrency] = useState(3);
  const [apiKey, setApiKey] = useState("");
  const [workflowName, setWorkflowName] = useState("MiniMax H3 · 15秒 API 工作流");
  const [workflowJson, setWorkflowJson] = useState("");
  const [allowInsecureTls, setAllowInsecureTls] = useState(false);
  const [showKey, setShowKey] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [switchingBackend, setSwitchingBackend] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<TextModelConnection | null>(null);

  const activeVideoBackend = videoBackendSettings?.activeBackend ?? "api";
  const isComfyVideo = activeTab === "video" && activeVideoBackend === "comfyui";
  const settings = activeTab === "image"
    ? imageSettings
    : activeTab === "video"
      ? isComfyVideo ? comfyUIVideoSettings : videoSettings
      : textSettings;
  const isImage = activeTab === "image";
  const isVideo = activeTab === "video";

  useEffect(() => {
    if (activeTab === "image") {
      setBaseUrl(imageSettings?.baseUrl || "");
      setModel(imageSettings?.model || "");
      setConcurrency(imageSettings?.concurrency ?? 3);
      return;
    }
    if (activeTab === "video") {
      if (isComfyVideo) {
        setBaseUrl(comfyUIVideoSettings?.baseUrl || "");
        setModel("MiniMax H3");
        setWorkflowName(comfyUIVideoSettings?.workflowName || "MiniMax H3 · 15秒 API 工作流");
        setWorkflowJson(comfyUIVideoSettings?.workflowJson || "");
        setAllowInsecureTls(comfyUIVideoSettings?.allowInsecureTls ?? false);
      } else {
        setBaseUrl(videoSettings?.baseUrl || "");
        setModel(videoSettings?.model || "");
        setConcurrency(videoSettings?.concurrency ?? 3);
      }
      return;
    }
    setBaseUrl(textSettings?.baseUrl || "");
    setModel(textSettings?.model || "");
  }, [activeTab, comfyUIVideoSettings, imageSettings, isComfyVideo, textSettings, videoSettings]);

  const hasCredential = "hasCredential" in (settings ?? {})
    ? Boolean((settings as TextModelSettings | ImageModelSettings | VideoModelSettings).hasCredential)
    : false;
  const endpointChanged = !isComfyVideo && hasCredential &&
    baseUrl.trim().replace(/\/+$/, "") !== settings?.baseUrl.replace(/\/+$/, "");
  const reuseCredential = hasCredential && !endpointChanged;
  function editAddress(address:string) {
    if(baseUrl.trim().replace(/\/+$/, "") !== address.trim().replace(/\/+$/, "")){
      setApiKey("");
      setShowKey(false);
    }
    setBaseUrl(address);
    setMessage(null);setTestResult(null);
  }
  const hasUnsavedChanges = isComfyVideo
    ? Boolean(
      baseUrl.trim() !== comfyUIVideoSettings?.baseUrl
      || workflowName.trim() !== comfyUIVideoSettings?.workflowName
      || workflowJson.trim() !== comfyUIVideoSettings?.workflowJson
      || allowInsecureTls !== comfyUIVideoSettings?.allowInsecureTls,
    )
    : Boolean(
      baseUrl.trim() !== settings?.baseUrl
      || model.trim() !== settings?.model
      || apiKey.trim()
      || (isImage && concurrency !== imageSettings?.concurrency)
      || (isVideo && concurrency !== videoSettings?.concurrency),
    );
  const canSave = isComfyVideo
    ? Boolean(baseUrl.trim() && workflowName.trim() && workflowJson.trim() && hasUnsavedChanges && !saving)
    : Boolean(
      baseUrl.trim()
        && model.trim()
        && (reuseCredential || apiKey.trim())
        && hasUnsavedChanges
        && !saving,
    );
  const canTest = Boolean(settings?.configured && !hasUnsavedChanges && !saving && !testing);

  const switchTab = (tab: SettingsTab) => {
    if (tab === activeTab) return;
    setActiveTab(tab);
    setApiKey("");
    setShowKey(false);
    setMessage(null);
    setError(null);
    setTestResult(null);
  };

  const switchVideoBackend = async (backend: "api" | "comfyui") => {
    if (backend === activeVideoBackend || switchingBackend) return;
    setSwitchingBackend(true);
    setMessage(null);
    setError(null);
    setTestResult(null);
    try {
      onVideoBackendSettingsChange(await saveVideoBackend(backend));
      setApiKey("");
      setShowKey(false);
    } catch (switchError: unknown) {
      setError(switchError instanceof Error ? switchError.message : "视频通道切换失败");
    } finally {
      setSwitchingBackend(false);
    }
  };

  const save = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setMessage(null);
    setError(null);
    setTestResult(null);
    try {
      const input = {
        baseUrl: baseUrl.trim(),
        model: model.trim(),
        ...(apiKey.trim() ? { apiKey: apiKey.trim() } : {}),
      };
      if (isImage) {
        onImageSettingsChange(await saveImageModelSettings({ ...input, concurrency }));
        setMessage("图像模型配置已安全保存，可以进行免生图连接测试。");
      } else if (isVideo) {
        if (isComfyVideo) {
          onComfyUIVideoSettingsChange(await saveComfyUIVideoSettings({
            baseUrl: baseUrl.trim(),
            workflowName: workflowName.trim(),
            workflowJson: workflowJson.trim(),
            allowInsecureTls,
          }));
          setMessage("云端 ComfyUI H3 配置已保存，可以进行免生成连接测试。");
        } else {
          onVideoSettingsChange(await saveVideoModelSettings({ ...input, concurrency }));
          setMessage("视频 API 配置已安全保存，可以进行免生成连接测试。");
        }
      } else {
        onTextSettingsChange(await saveTextModelSettings(input));
        setMessage("文本模型配置已安全保存，后续文本与剧本任务将使用这个模型。");
      }
      setApiKey("");
      setShowKey(false);
    } catch (saveError: unknown) {
      setError(saveError instanceof Error ? saveError.message : "模型配置保存失败");
    } finally {
      setSaving(false);
    }
  };

  const testConnection = async () => {
    if (!canTest) return;
    setTesting(true);
    setError(null);
    setMessage(null);
    setTestResult(null);
    try {
      setTestResult(
        isImage
          ? await testImageModelConnection()
          : isVideo
            ? isComfyVideo
              ? await testComfyUIVideoConnection()
              : await testVideoModelConnection()
            : await testTextModelConnection(),
      );
    } catch (testError: unknown) {
      setError(testError instanceof Error ? testError.message : "模型连接测试失败");
    } finally {
      setTesting(false);
    }
  };

  return (
    <main className="api-settings-page">
      <header className="settings-heading">
        <div>
          <h1>API 设置</h1>
          <p>由管理员统一配置本机模型。普通用户只能使用已启用的服务。</p>
        </div>
        <div className={settings?.configured && !hasUnsavedChanges ? "model-status configured" : "model-status"}>
          {settings?.configured && !hasUnsavedChanges ? <CheckCircle2 size={18} /> : <Server size={18} />}
          <span>{isImage ? "图像模型" : isVideo ? "视频模型" : "文本模型"}{settings && hasUnsavedChanges ? "有未保存修改" : settings?.configured ? "已配置" : "未配置"}</span>
        </div>
      </header>

      {loadError ? <div className="service-alert settings-alert" role="alert">{loadError}</div> : null}

      <div className="settings-model-tabs" role="tablist" aria-label="模型配置类型">
        <button
          type="button"
          className={activeTab === "text" ? "settings-model-tab active" : "settings-model-tab"}
          role="tab"
          aria-selected={activeTab === "text"}
          onClick={() => switchTab("text")}
        >
          <FileText size={18} />
          <span><strong>文本与剧本模型</strong><small>{textSettings?.configured ? "已配置" : "未配置"}</small></span>
        </button>
        <button
          type="button"
          className={activeTab === "image" ? "settings-model-tab active" : "settings-model-tab"}
          role="tab"
          aria-selected={activeTab === "image"}
          onClick={() => switchTab("image")}
        >
          <Image size={18} />
          <span><strong>图像生成模型</strong><small>{imageSettings?.configured ? "已配置" : "未配置"}</small></span>
        </button>
        <button
          type="button"
          className={activeTab === "video" ? "settings-model-tab active" : "settings-model-tab"}
          role="tab"
          aria-selected={activeTab === "video"}
          onClick={() => switchTab("video")}
        >
          <Video size={18} />
          <span><strong>视频生成模型</strong><small>{videoBackendSettings?.configured ? "已配置" : "未配置"}</small></span>
        </button>
      </div>

      {isVideo ? (
        <div className="video-backend-switch" aria-label="视频生成通道">
          <button
            type="button"
            className={activeVideoBackend === "api" ? "active" : ""}
            onClick={() => switchVideoBackend("api")}
            disabled={switchingBackend}
          >
            <Video size={19} />
            <span><strong>视频 API</strong><small>按模型时长与价格提交</small></span>
            <em>{videoBackendSettings?.apiConfigured ? "已配置" : "未配置"}</em>
          </button>
          <button
            type="button"
            className={activeVideoBackend === "comfyui" ? "active" : ""}
            onClick={() => switchVideoBackend("comfyui")}
            disabled={switchingBackend}
          >
            <CloudCog size={19} />
            <span><strong>云端 ComfyUI H3</strong><small>自租 GPU · 单条最长 15 秒</small></span>
            <em>{videoBackendSettings?.comfyuiConfigured ? "已配置" : "未配置"}</em>
          </button>
        </div>
      ) : null}

      <div className="settings-layout">
        <form className="settings-form" onSubmit={save} onChange={()=>{setMessage(null);setTestResult(null);setError(null)}}>
          <div className="settings-section-heading">
            {isImage ? <Image size={20} /> : isComfyVideo ? <CloudCog size={20} /> : isVideo ? <Video size={20} /> : <Server size={20} />}
            <div>
              <h2>{isImage ? "图像生成 API" : isComfyVideo ? "自有云端 · ComfyUI MiniMax H3" : isVideo ? "视频生成 API" : "文本生成 API"}</h2>
              <p>{isImage ? "用于角色、场景与物品参考图；请按你选择的服务商文档填写。" : isComfyVideo ? "参考图直接上传到你的云端实例，不经过第三方视频 API；任务自动按 15 秒拆分。" : isVideo ? "用于视频生成；请确认所选服务兼容平台当前的提交格式。" : "用于小说分析、剧本改编和分镜提示词生成；请使用兼容接口。"}</p>
            </div>
          </div>

          {isVideo && !isComfyVideo && profiles.length>0 && <div className="settings-field">
            <span>HappyWan · 苏沐 H8</span>
            {profiles.map(p => <button type="button" key={p.model} className={model===p.model && baseUrl===p.baseUrl ? "button primary" : "button secondary"}
              onClick={() => {setModel(p.model);editAddress(p.baseUrl);setTestResult(null);setError(null);}}>
              {p.model} · {p.perClipFen ? (p.perClipFen/100)+" 元/条" : (p.perSecondFen/100)+" 元/秒"}
            </button>)}
            <small>720p · 每条 4–45 秒，按剧情实际分段。价格按人民币估算，以账户分组账单为准。选择后填写密钥并保存。</small>
          </div>}
          <label className="settings-field">
            <span>接口地址</span>
            <input
              type="url"
              value={baseUrl}
              onChange={(event) => editAddress(event.target.value)}
              placeholder={isComfyVideo ? "https://你的 ComfyUI 访问地址" : "https://服务商提供的接口地址/v1"}
              autoComplete="off" spellCheck={false}
              required
            />
            <small>{isComfyVideo ? "填写云机服务商提供的 ComfyUI HTTPS 访问地址；不要把这个地址分享给他人。" : "请自行查阅所选服务商文档，填写兼容接口的根地址。"}</small>
          </label>

          {!isComfyVideo ? <label className="settings-field">
            <span>模型 ID</span>
            <input
              value={model}
              onChange={(event) => setModel(event.target.value)}
              placeholder="填写服务商文档中的模型 ID"
              autoComplete="off"
              required
            />
            <small>必须与服务商后台或接口文档中的模型 ID 完全一致，包括大小写、空格和符号。</small>
          </label> : null}

          {isImage || (isVideo && !isComfyVideo) ? (
            <label className="settings-field">
              <span>最大并发数</span>
              <input
                type="number"
                min={1}
                max={isImage ? 8 : 200}
                step={1}
                value={concurrency || ""}
                onChange={(event) => setConcurrency(Number(event.target.value))}
                required
              />
              <small>
                {isImage
                  ? "同一批资产同时生成的任务数；建议先用 3，可在 1–8 之间调整。"
                  : "视频 API 可设 1–200 路。只并行处理本批独立片段，实际并发以账号额度和服务商限制为准。"}
              </small>
            </label>
          ) : null}

          {!isComfyVideo ? <label className="settings-field">
            <span>API 密钥</span>
            <div className="secret-input">
              <input
                type={showKey ? "text" : "password"}
                value={apiKey}
                onChange={(event) => setApiKey(event.target.value)}
                placeholder={reuseCredential ? "已安全保存，留空则不修改" : "粘贴服务商提供的 API Key"}
                autoComplete="new-password"
                required={!reuseCredential} spellCheck={false}
              />
              <button
                type="button"
                onClick={() => setShowKey((visible) => !visible)}
                aria-label={showKey ? "隐藏密钥" : "显示密钥"}
              >
                {showKey ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
            </div>
            {endpointChanged ? <small role="status">接口地址已更换，请填写新地址对应的密钥。原密钥不会沿用。</small>
              : <small>已保存的密钥不会回传到浏览器，也不会写入项目数据库。</small>}
          </label> : (
            <>
              <label className="settings-field">
                <span>工作流名称</span>
                <input
                  value={workflowName}
                  onChange={(event) => setWorkflowName(event.target.value)}
                  placeholder="MiniMax H3 · 15秒 API 工作流"
                  autoComplete="off"
                  required
                />
              </label>
              <label className="settings-field workflow-field">
                <span>ComfyUI API 工作流 JSON</span>
                <input
                  className="workflow-file-input"
                  type="file"
                  accept="application/json,.json"
                  onChange={async (event) => {
                    const file = event.target.files?.[0];
                    if (!file) return;
                    setWorkflowName(file.name.replace(/\.json$/i, ""));
                    setWorkflowJson(await file.text());
                  }}
                />
                <span className="workflow-upload-hint"><Upload size={15} />选择 ComfyUI “导出（API 格式）”的 JSON 文件</span>
                <textarea
                  value={workflowJson}
                  onChange={(event) => setWorkflowJson(event.target.value)}
                  placeholder={'在工作流中把提示词改为 {{prompt}}，第一张参考图改为 {{reference_1}}；还可使用 {{reference_2}}、{{seconds}}、{{width}}、{{height}}、{{seed}}。'}
                  spellCheck={false}
                  required
                />
                <small>必须使用 API 格式工作流，不是普通界面工作流。至少包含 {"{{prompt}}"} 和 {"{{reference_1}}"}；MP4 必须由 SaveVideo 节点输出。</small>
              </label>
              <label className="settings-checkbox-field">
                <input
                  type="checkbox"
                  checked={allowInsecureTls}
                  onChange={(event) => setAllowInsecureTls(event.target.checked)}
                />
                <span>
                  <strong>允许当前云机使用自签名 HTTPS 证书</strong>
                  <small>仅在 AutoDL 地址出现证书校验失败时开启；只影响这个 ComfyUI 连接。</small>
                </span>
              </label>
            </>
          )}

          {isImage && <p className="credential-test-note">
            {hasUnsavedChanges ? "修改后先保存配置，再点「免生图测试连接」。" : "先点「免生图测试连接」核对模型列表，再去资产工作台试生成一张图片。"}
            {" "}图像 API 密钥由服务商提供。明琰管理.key 只用于登录管理中心。
          </p>}
          {error ? <p className="form-error" role="alert">{error}</p> : null}
          {message ? <p className="settings-success" role="status">{message}</p> : null}
          {testResult && !hasUnsavedChanges ? (
            <p className="connection-success" role="status">
              <CheckCircle2 size={15} />
              {testResult.message} · {testResult.model} · {testResult.latencyMs} ms
            </p>
          ) : null}

          <div className="settings-actions">
            <button className="button secondary" type="button" disabled={!canTest} onClick={testConnection}>
              <Server size={17} />
              {testing ? "正在测试…" : isImage ? "免生图测试连接" : isComfyVideo ? "测试 ComfyUI 与工作流" : isVideo ? "免生成测试连接" : "测试连接"}
            </button>
            <button className="button primary" type="submit" disabled={!canSave}>
              <KeyRound size={17} />
              {saving ? "正在保存…" : settings?.configured ? "更新配置" : "保存配置"}
            </button>
          </div>
        </form>

        <aside className="credential-note">
          <div className="credential-note-icon"><LockKeyhole size={23} /></div>
          <h2>{isComfyVideo ? "云端实例由你掌控" : "密钥保存在系统凭据库"}</h2>
          <p>{isComfyVideo ? "平台只保存 6006 映射地址和工作流；参考图会直接上传到你的 ComfyUI input 目录。" : "macOS 使用钥匙串，Windows 使用凭据管理器。项目同步不包含模型配置和密钥。"}</p>
          {isImage || isVideo ? <p className="credential-test-note">{isComfyVideo ? "连接测试只读取 ComfyUI 系统状态，不会运行 H3 工作流或产生云端算力任务。" : `连接测试只读取服务商模型列表，不会生成${isImage ? "图片" : "视频"}，也不会消耗生成额度。`}</p> : null}
          {isVideo && !isComfyVideo ? <p className="credential-test-note">视频参考图和样音只通过服务商素材库提供。缺少素材或配置不匹配时，提交会暂停。</p> : null}
          {isComfyVideo ? <p className="credential-test-note">H3 官方开源版单条最长 15 秒；平台会自动拆分，不会把 Seedance 的 30 秒规则套到 H3。</p> : null}
          <dl>
            <div><dt>服务方式</dt><dd>{isComfyVideo ? "自有云端 ComfyUI" : "平台统一接入"}</dd></div>
            <div><dt>模型</dt><dd>{model || "尚未填写"}</dd></div>
            {(isImage || isVideo) ? <div><dt>并发任务</dt><dd>{isComfyVideo ? "1（单卡串行）" : concurrency}</dd></div> : null}
            <div><dt>{isComfyVideo ? "工作流" : "凭据状态"}</dt><dd>{isComfyVideo ? comfyUIVideoSettings?.workflowConfigured ? "已导入" : "尚未导入" : endpointChanged ? "需要新密钥" : hasCredential ? "已安全保存" : "尚未保存"}</dd></div>
            <div><dt>数据位置</dt><dd>{isComfyVideo ? "本机 + 你的云端" : "仅限这台电脑"}</dd></div>
          </dl>
        </aside>
      </div>
    </main>
  );
}
