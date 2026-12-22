import { WifiOff } from "lucide-react";
import { useEffect, useState, type ComponentType } from "react";
import { useD1Alerts, useEventAlerts, useScreeningAlerts } from "./alerts";
import { Header } from "./components/Header";
import { ConfirmHost, Toasts } from "./components/Overlays";
import { RedAlertBanner } from "./components/RedAlert";
import { ALL_PAGES, pagesOf, Sidebar, type PageId } from "./components/Sidebar";
import { Alert } from "./components/ui";
import { useApp } from "./context";
import { Activity } from "./pages/Activity";
import { Assistant } from "./pages/Assistant";
import { Joints } from "./pages/Joints";
import { D1Control } from "./pages/d1/D1Control";
import { D1Dashboard } from "./pages/d1/D1Dashboard";
import { D1Events } from "./pages/d1/D1Events";
import { D1Screening } from "./pages/d1/D1Screening";
import { D1Setup } from "./pages/d1/D1Setup";
import { D1Survey } from "./pages/d1/D1Survey";
import { Dashboard } from "./pages/Dashboard";
import { Mapping } from "./pages/Mapping";
import { Navigation } from "./pages/Navigation";
import { Reception } from "./pages/Reception";
import { Sensors } from "./pages/Sensors";
import { Settings } from "./pages/Settings";
import { OnPrem } from "./pages/OnPrem";
import { Teleop } from "./pages/Teleop";
import { ROBOTS } from "./robots";
import { cx } from "./util";

const PAGES: Record<PageId, ComponentType> = {
  dashboard: Dashboard,
  mapping: Mapping,
  navigation: Navigation,
  onprem: OnPrem,
  teleop: Teleop,
  reception: Reception,
  assistant: Assistant,
  joints: Joints,
  sensors: Sensors,
  activity: Activity,
  settings: Settings,
  d1: D1Dashboard,
  "d1-control": D1Control,
  "d1-events": D1Events,
  "d1-screening": D1Screening,
  "d1-survey": D1Survey,
  "d1-setup": D1Setup,
};

function pageFromHash(): PageId {
  const h = window.location.hash.replace(/^#\/?/, "") as PageId;
  return ALL_PAGES.includes(h) ? h : "dashboard";
}

export default function App() {
  const { offline, state } = useApp();
  useEventAlerts();
  useD1Alerts();
  useScreeningAlerts();
  const robot = state?.robot;
  const [page, setPage] = useState<PageId>(pageFromHash);
  const [expanded, setExpanded] = useState(true);
  const [hovered, setHovered] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    const f = () => {
      setPage(pageFromHash());
      window.scrollTo({ top: 0 });
    };
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);

  // a page of the other robot (old bookmark, or just switched): open this robot's dashboard instead
  useEffect(() => {
    if (robot && !pagesOf(robot).includes(pageFromHash())) window.location.replace(`#/${ROBOTS[robot].home}`);
  }, [robot]);

  const shown: PageId = robot && !pagesOf(robot).includes(page) ? (ROBOTS[robot].home as PageId) : page;
  const Page = PAGES[shown];
  return (
    <div className="min-h-screen xl:flex">
      <Sidebar page={shown} open={expanded || hovered} mobileOpen={mobileOpen} onHover={setHovered} onNavigate={() => setMobileOpen(false)} />
      {mobileOpen && <div className="fixed inset-0 z-40 bg-gray-900/50 xl:hidden" onClick={() => setMobileOpen(false)} />}
      <div className={cx("min-w-0 flex-1 transition-all duration-300 ease-in-out", expanded ? "xl:ml-[290px]" : "xl:ml-[90px]")}>
        {/* the red alert stays under the header on every page while it rings (whichever robot is selected) */}
        <div className="sticky top-0 z-40">
          <Header onToggle={() => (window.innerWidth >= 1280 ? setExpanded((e) => !e) : setMobileOpen((o) => !o))} />
          <RedAlertBanner />
        </div>
        <main className="mx-auto max-w-(--breakpoint-2xl) p-4 md:p-6">
          {offline && (
            <Alert variant="error" title="The console server is not answering" className="mb-6">
              <span className="flex items-center gap-2">
                <WifiOff className="h-4 w-4" /> Start it again with Start-AgiBot-Console.bat - this page reconnects by itself. Until then it shows the last values it received.
              </span>
            </Alert>
          )}
          <Page />
        </main>
      </div>
      <ConfirmHost />
      <Toasts />
    </div>
  );
}
