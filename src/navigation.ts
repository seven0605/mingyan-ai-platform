import {
  PanelsTopLeft, Workflow, Sparkles, Boxes, House,
  Clapperboard, BookOpen,
  Cloud,
  Code2,
  FileText,
  FolderOpen,
  FolderKanban,
  LayoutDashboard,
  Library,
  PackageOpen,
  PanelTop,
  Plug,
  Video,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { PageId } from "./types";

interface PageDefinition {
  label: string;
  icon: LucideIcon;
  dividerBefore?: boolean;
}

// The sidebar, feature links and project menu share the same labels and icons.
export const pages: Record<PageId, PageDefinition> = {
  workspace: { label: "首页", icon: House },
  projects: { label: "我的项目", icon: FolderOpen },
  film: { label: "一键成片", icon: Sparkles },
  director: { label: "导演模式", icon: PanelsTopLeft },
  canvas: { label: "无限画布", icon: Workflow },
  overview: { label: "项目概览", icon: LayoutDashboard, dividerBefore: true },
  source: { label: "原文与剧本", icon: FileText },
  storyboard: { label: "分镜工作台", icon: Clapperboard },
  assets: { label: "角色·场景·物品", icon: Boxes },
  video: { label: "视频生成", icon: Video },
  prompts: { label: "提示词模板", icon: PanelTop },
  skills: { label: "自用 Skill 库", icon: BookOpen },
  tasks: { label: "任务中心", icon: FolderKanban, dividerBefore: true },
  plugins: { label: "插件管理", icon: Plug },
  api: { label: "API 设置", icon: Code2 },
  sync: { label: "跨设备同步", icon: Cloud },
  library: { label: "素材库", icon: Library, dividerBefore: true },
  export: { label: "成片导出", icon: PackageOpen },
};

export const pageIds = (Object.keys(pages) as PageId[]).filter(id=>!["api","plugins"].includes(id));
export const projectTools: PageId[] = [
  "film", "director", "overview", "source", "storyboard", "assets", "video", "tasks", "library", "export",
];
