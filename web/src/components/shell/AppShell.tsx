import { Plus, Film, Settings2, LayoutGrid, SlidersHorizontal, BookOpen, Clapperboard, Layers, Menu, ReceiptText, Wallet, X } from "lucide-react";
import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { projectRoutes } from "../../app/routes";
import { RouteTransition } from "../../shared/motion";
import { MiseLogo } from "../brand/MiseLogo";
import { IconButton } from "../ui/CommandButton";
import links from "./SidebarLinks.module.css";
import mobile from "./MobileNavigation.module.css";
import styles from "./AppShell.module.css";

const breadcrumbLabel = "项目位置";
const primaryNavigationLabel = "主导航";
const mobileMenuLabel = "打开导航菜单";
const closeMobileMenuLabel = "关闭导航菜单";

export interface AppShellProps {
  project: { id: string; title: string } | null;
  breadcrumb: ReactNode;
  projectNavigation?: ReactNode;
  accountAction: ReactNode;
  billingAction: ReactNode;
  onBeforeNavigate?: () => boolean;
  children: ReactNode;
}

function HomeNavigation({
  onBeforeNavigate,
  pathname,
}: {
  onBeforeNavigate?: () => boolean;
  pathname: string;
}) {
  const location = useLocation();
  const section = new URLSearchParams(location.search).get("section");
  const creating = new URLSearchParams(location.search).has("create");
  const current = (key: string | null) => !creating && pathname === projectRoutes.list && section === key ? "page" : undefined;
  function handleNavigate(event: MouseEvent<HTMLAnchorElement>) {
    if (onBeforeNavigate && !onBeforeNavigate()) event.preventDefault();
  }

  return (
    <nav className="workbench-primary-navigation" aria-label={primaryNavigationLabel}>
      <Link to="/projects?create=script" aria-current={creating ? "page" : undefined} onClick={handleNavigate}>
        <Plus size={17} aria-hidden /><span>新建项目</span>
      </Link>
      <Link to={projectRoutes.list} aria-current={current(null)} onClick={handleNavigate}>
        <Clapperboard size={17} strokeWidth={1.75} aria-hidden="true" />
        <span>我的项目</span>
      </Link>
      <Link to="/projects?section=assets" aria-current={current("assets")} onClick={handleNavigate}>
        <Layers size={17} strokeWidth={1.75} aria-hidden="true" />
        <span>资产库</span>
      </Link>
      <Link to="/projects?section=films" aria-current={current("films")} onClick={handleNavigate}>
        <Film size={17} strokeWidth={1.75} aria-hidden/><span>成片库</span>
      </Link>
      <details className={links.advanced} open={["templates", "canvas", "models"].includes(section ?? "")}>
        <summary><SlidersHorizontal size={17} strokeWidth={1.75} aria-hidden/>高级工具</summary>
        <Link to="/projects?section=canvas" aria-current={current("canvas")} onClick={handleNavigate}>
          <LayoutGrid size={16} aria-hidden/><span>无限画布</span>
        </Link>
        <Link to="/projects?section=templates" aria-current={current("templates")} onClick={handleNavigate}>
          <BookOpen size={16} strokeWidth={1.75} aria-hidden/><span>提示词库</span>
        </Link>
        <Link to="/projects?section=models" aria-current={current("models")} onClick={handleNavigate}>
          <Settings2 size={16} aria-hidden/><span>默认模型</span>
        </Link>
      </details>
      <NavLink
        to={projectRoutes.wallet}
        aria-current={pathname === projectRoutes.wallet ? "page" : undefined}
        onClick={handleNavigate}
      >
        <Wallet size={17} strokeWidth={1.75} aria-hidden="true" />
        <span>充值</span>
      </NavLink>
      <NavLink
        to={projectRoutes.orders}
        aria-current={pathname === projectRoutes.orders ? "page" : undefined}
        onClick={handleNavigate}
      >
        <ReceiptText size={17} strokeWidth={1.75} aria-hidden="true" />
        <span>订单</span>
      </NavLink>
    </nav>
  );
}

export function AppShell({
  accountAction,
  billingAction,
  breadcrumb,
  children,
  onBeforeNavigate,
  project,
  projectNavigation,
}: AppShellProps) {
  const location = useLocation();
  const mobileMenuId = useId();
  const menuButtonRef = useRef<HTMLButtonElement | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  useEffect(() => setMobileMenuOpen(false), [location.key]);

  function handleBrandNavigate(event: MouseEvent<HTMLAnchorElement>) {
    if (onBeforeNavigate && !onBeforeNavigate()) event.preventDefault();
  }

  function handleHeaderKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== "Escape" || !mobileMenuOpen) return;
    event.preventDefault();
    setMobileMenuOpen(false);
    window.queueMicrotask(() => menuButtonRef.current?.focus());
  }

  const navigation = projectNavigation ?? (
    <HomeNavigation pathname={location.pathname} onBeforeNavigate={onBeforeNavigate} />
  );

  return (
    <div className={`${styles.shell} workbench-shell ${project ? "has-project" : "is-global"}`}>
      <header className={`${styles.sidebar} workbench-topbar`} onKeyDown={handleHeaderKeyDown}>
        <div className={`${styles.sidebarBrandRow} workbench-topbar-leading`}>
          <Link
            className={`${styles.brand} workbench-brand`}
            to={projectRoutes.list}
            aria-label="mise studio"
            onClick={handleBrandNavigate}
          >
            <MiseLogo />
          </Link>
          {breadcrumb ? (
            <nav
              className={`${styles.breadcrumb} workbench-breadcrumb`}
              aria-label={breadcrumbLabel}
            >
              {breadcrumb}
            </nav>
          ) : null}
        </div>

        <div className={`${links.sidebarNav} workbench-topbar-navigation`}>{navigation}</div>

        <div className={`${styles.sidebarFooter} workbench-topbar-actions`}>
          {billingAction}
          {accountAction}
        </div>

        <IconButton
          ref={menuButtonRef}
          className={`${mobile.menuButton} workbench-menu-button`}
          label={mobileMenuOpen ? closeMobileMenuLabel : mobileMenuLabel}
          icon={mobileMenuOpen ? <X size={19} /> : <Menu size={19} />}
          aria-expanded={mobileMenuOpen}
          aria-controls={mobileMenuId}
          onClick={() => setMobileMenuOpen((current) => !current)}
        />

        <div
          id={mobileMenuId}
          className={`${mobile.mobileMenu} workbench-mobile-menu`}
          role="region"
          aria-label="移动端导航菜单"
          hidden={!mobileMenuOpen}
        >
          {mobileMenuOpen ? (
            <>
              <div className="workbench-mobile-navigation">{navigation}</div>
              <div className="workbench-mobile-actions">
                {billingAction}
                {accountAction}
              </div>
            </>
          ) : null}
        </div>
      </header>

      <div className={`${styles.body} workbench-body`}>
        <main
          className={`${styles.content} workbench-content`}
          data-full-bleed={/\/storyboard$/.test(location.pathname) ? "true" : undefined}
        >
          <RouteTransition routeKey={location.pathname}>{children}</RouteTransition>
        </main>
      </div>
    </div>
  );
}
