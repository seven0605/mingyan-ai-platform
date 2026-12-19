import { Modal } from "./Modal";
import { useLayoutEffect, useRef, useState, type RefObject } from "react";
import type { NewProjectInput } from "../lib/api";
import { X } from "lucide-react";

interface CreateProjectDialogProps {
  open: boolean;
  onClose: () => void;
  onCreate: (input: NewProjectInput) => Promise<unknown>;
  back: RefObject<(() => void) | null>;
  director: boolean;
}

export function CreateProjectDialog({ open, onClose, onCreate, back, director }: CreateProjectDialogProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const pending = useRef(false);
  const attempt = useRef<NewProjectInput | null>(null);

  const close = () => {
    if (pending.current) return;
    setSubmitError(null);
    onClose();
  };

  useLayoutEffect(() => {
    if (!open) return;
    back.current = close;
    return () => { back.current = null; };
  });
  if (!open) return null;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!name.trim() || pending.current) return;
    pending.current = true;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const title = name.trim(), details = description.trim();
      if (!attempt.current || attempt.current.name !== title || attempt.current.description !== details) {
        attempt.current = {name: title, description: details, creationId: crypto.randomUUID()};
      }
      await onCreate(attempt.current);
      attempt.current = null;
      setName("");
      setDescription("");
      onClose();
    } catch (error: unknown) {
      setSubmitError(error instanceof Error ? error.message : "创建项目失败");
    } finally {
      pending.current = false;
      setSubmitting(false);
    }
  };

  return (
    <Modal className="dialog" dismissOutside="backdrop" initialFocus="input" aria-labelledby="create-project-title" onDismiss={close}>
        <div className="dialog-header">
          <div>
            <p className="section-label">{director ? "导演模式" : "新建工作区"}</p>
            <h2 id="create-project-title">创建视频项目</h2>
          </div>
          <button className="icon-button" type="button" aria-label="关闭" disabled={submitting} onClick={close}>
            <X size={18} />
          </button>
        </div>

        {director && <p className="dr-create-hint">创建后从「解析小说」开始。每一步都可以先修改，再确认。</p>}
        <form onSubmit={submit}>
          <label>
            项目名称
            <input
              maxLength={120}
              disabled={submitting}
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder={director ? "填写剧名或小说名" : "例如：品牌故事短片"}
            />
          </label>
          <label>
            项目说明
            <textarea
              disabled={submitting}
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              placeholder={director ? "可选，记录改编方向、画面风格或集数" : "简要描述视频主题和目标"}
              rows={3}
            />
          </label>
          {submitError ? <p className="form-error" role="alert">{submitError}</p> : null}
          <div className="dialog-actions">
            <button className="button secondary" type="button" onClick={close} disabled={submitting}>
              取消
            </button>
            <button className="button primary" type="submit" disabled={!name.trim() || submitting}>
              {submitting ? "正在创建…" : "创建项目"}
            </button>
          </div>
        </form>
    </Modal>
  );
}
