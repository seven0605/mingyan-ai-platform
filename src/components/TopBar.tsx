import { Bell, CircleUserRound } from "lucide-react";
export function TopBar() {
  return <header className="topbar">
    <div className="topbar-drag-region" />
    <button className="icon-button" type="button" aria-label="通知"><Bell size={19} strokeWidth={1.8}/></button>
    <button className="avatar-button" type="button" aria-label="账户"><CircleUserRound size={24} strokeWidth={1.6}/></button>
  </header>;
}
