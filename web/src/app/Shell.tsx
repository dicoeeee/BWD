import { lazy, Suspense, useLayoutEffect, useMemo, useState } from "react";
import { Link, Navigate, useLocation } from "react-router";
import { useQuery } from "@tanstack/react-query";
import {
  BookOpen, Box, Boxes, ChevronRight, ClipboardList, FlaskConical, LayoutDashboard,
  Moon, PanelLeftClose, PanelLeftOpen, Sun, Workflow,
} from "lucide-react";
import { client, readiness } from "@/api/client";
import { Workspace, scopedUrl, useFilters, type Theme } from "@/lib/scope";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { SkillSelector } from "@/components/skill/SkillSelector";
import { Overview } from "@/features/overview/Overview";
import { Audit } from "@/features/audit/Audit";
import { ActiveRelease, DemoControls } from "./Toolbar";

const Evaluation = lazy(() => import("@/features/evaluation/Evaluation"));
const Workbench = lazy(() => import("@/features/workbench/Workbench"));
const Knowledge = lazy(() => import("@/features/kb/Knowledge"));

const menus = [
  ["/overview", "总览与周报", LayoutDashboard],
  ["/kb", "知识与案例库", BookOpen],
  ["/workbench", "Skill 演进工作台", Workflow],
  ["/evaluation", "评测与发布中心", FlaskConical],
  ["/audit", "任务与证据审计", ClipboardList],
] as const;
const acceptsAll = (route: string) => ["/overview", "/audit", "/workbench"].includes(route);
const identities = ["reviewer", "alpha", "beta", "gamma"];

export function Shell() {
  const { pathname, search } = useLocation();
  const { params, update } = useFilters();
  const embed = params.get("embed") === "1";
  const [collapsed, collapse] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => localStorage.getItem("theme") === "dark" ? "dark" : "light");
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }, [theme]);

  const [demoUser, setDemoUser] = useState(() =>
    identities.find(id => id === sessionStorage.getItem("demoUser")) ?? "reviewer");
  const ready = useQuery({ queryKey: ["readyz"], queryFn: readiness });
  const mock = ready.data?.mock_faults_enabled === true;
  const caller = mock && ready.data?.adapter_modes.auth === "mock_header" ? demoUser : null;
  const api = useMemo(() => client(caller), [caller]);
  const skills = useQuery({
    queryKey: ["skills", caller], queryFn: api.skills, enabled: !!ready.data,
  });
  const menu = menus.find(([path]) => path === pathname);
  if (!menu) return <Navigate to={"/overview" + search} replace />;
  if (ready.error) return <Failure error={ready.error} retry={ready.refetch} />;
  if (skills.error) return <Failure error={skills.error} retry={skills.refetch} />;
  if (!skills.data) return <Loading />;
  const visible = skills.data;
  if (!visible.length) return <Empty>当前身份没有可见的 Skill</Empty>;
  const fallback = visible.find(s => s.skill_id === "ci-self-healing")?.skill_id ?? visible[0].skill_id;
  const selected = params.get("skill_id");
  const skill = selected && (visible.some(s => s.skill_id === selected) ||
    (selected === "all" && acceptsAll(pathname))) ? selected : fallback;
  if (selected !== skill) {
    const next = new URLSearchParams(params);
    next.set("skill_id", skill);
    if (selected) {
      next.delete("task");
      next.delete("offset");
    }
    return <Navigate replace to={pathname + "?" + next} />;
  }
  const toggle = collapsed ? "展开导航" : "收起导航";
  return <Workspace.Provider value={{ theme, api, caller, visible, skill }}>
    <div className={`shell ${collapsed ? "collapsed" : ""} ${embed ? "embed" : ""}`}>
      {!embed && <aside>
        <div className="brand">
          {!collapsed && <><span><Boxes size={21} /></span>BWD</>}
          <Button className="icon ml-auto" title={toggle} onClick={() => collapse(!collapsed)}>
            {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
          </Button>
        </div>
        <nav aria-label="主导航">
          {!collapsed && <p>工作空间</p>}
          {menus.map(([path, label, Icon]) => <Link key={path} title={label} aria-label={label}
            aria-current={path === pathname ? "page" : undefined}
            to={scopedUrl(path, params, skill === "all" && !acceptsAll(path) ? fallback : skill)}>
            <Icon size={18} />{!collapsed && label}
          </Link>)}
        </nav>
        <div className="account">
          <b>{caller?.[0].toUpperCase() ?? "U"}</b>
          {!collapsed && (caller ? <Select aria-label="演示身份" value={caller} onChange={e => {
            sessionStorage.setItem("demoUser", e.target.value);
            setDemoUser(e.target.value);
            update({ offset: null, task: null, week_key: null, product_id: null,
              primary_category: null, release_id: null }, true);
          }}>{identities.map(id => <option key={id} value={id}>{id}</option>)}</Select> : "企业身份")}
        </div>
      </aside>}
      <div className="min-w-0 flex-1">
        {!embed && <header>
          <div className="crumb"><Box size={16} /> BWD <ChevronRight size={13} /><strong>{menu[1]}</strong></div>
          <SkillSelector aggregate={acceptsAll(pathname)} />
          <ActiveRelease />
          <div className="ml-auto flex items-center gap-3">
            {mock && <DemoControls />}
            <Button className="icon" title={theme === "light" ? "切换深色" : "切换浅色"}
              onClick={() => setTheme(theme === "light" ? "dark" : "light")}>
              {theme === "light" ? <Moon /> : <Sun />}
            </Button>
          </div>
        </header>}
        <main key={pathname + caller}>
          {pathname === "/overview" ? <Overview /> : pathname === "/audit" ? <Audit /> :
            pathname === "/workbench" ? <Suspense fallback={<Loading />}><Workbench key={skill} /></Suspense> :
            pathname === "/kb" ? <Suspense fallback={<Loading />}><Knowledge /></Suspense> :
            <Suspense fallback={<Loading />}><Evaluation key={skill} /></Suspense>}
        </main>
      </div>
    </div>
  </Workspace.Provider>;
}
