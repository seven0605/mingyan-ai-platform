import { Film, LayoutGrid, ChevronUp } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { pageIds, pages } from "../navigation";
import type { PageId } from "../types";

const navigation = pageIds.map(id => ({ id, ...pages[id] }));

interface SidebarProps {
  activePage: PageId;
  onNavigate: (page: PageId) => void;
}

export function Sidebar({ activePage, onNavigate }: SidebarProps) {
  const selected = useRef<HTMLButtonElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const [expanded, setExpanded] = useState(false);
  const open = (page: PageId) => {
    setExpanded(false);
    onNavigate(page);
  };
  useEffect(() => setExpanded(false), [activePage]);
  useEffect(() => {
    if (expanded) return;
    selected.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [activePage, expanded]);

  return (
    <aside className="sidebar" onKeyDown={event => {
      if (event.key === "Escape" && expanded) {
        setExpanded(false);
        toggle.current?.focus();
      }
    }}>
      <div className="nav-brand-row">
      <button className="brand" type="button" onClick={() => open("workspace")}>
        <img src="/assets/brand-mark.png" alt="明琰AI平台标志" />
        <span>明琰AI平台</span>
      </button>

        <button className="nav-expand" ref={toggle} type="button" aria-controls="site-navigation"
          aria-expanded={expanded} onClick={() => setExpanded(value=>!value)}>
          {expanded ? <ChevronUp size={16}/> : <LayoutGrid size={16}/>}
          {expanded ? "收起" : "全部功能"}
        </button>
      </div>
      <nav id="site-navigation" className={expanded ? "navigation expanded" : "navigation"} aria-label="主导航">
        {navigation.map(({ id, label, icon: Icon, dividerBefore }) => (
          <div className={dividerBefore ? "navigation-group divider" : "navigation-group"} key={id}>
            <button
              className={activePage === id ? "nav-item active" : "nav-item"}
              type="button"
              onClick={() => open(id)}
              ref={activePage === id ? selected : null}
              aria-label={label}
              title={label}
              aria-current={activePage === id ? "page" : undefined}
            >
              <Icon size={19} strokeWidth={1.8} />
              <span>{label}</span>
            </button>
          </div>
        ))}
      </nav>

      <div className="sidebar-footer">
        <Film size={16} strokeWidth={1.7} />
        <span>本机存储 · 明琰创作空间</span>
      </div>
    </aside>
  );
}
