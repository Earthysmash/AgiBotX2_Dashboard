import { WifiOff } from "lucide-react";
import { useEffect, useState, type ComponentType } from "react";
import { Header } from "./components/Header";
import { AskHost, ConfirmHost, Toasts } from "./components/Overlays";
import { PAGES, Sidebar, type PageId } from "./components/Sidebar";
import { Alert } from "./components/ui";
import { useApp } from "./context";
import { Dashboard } from "./pages/Dashboard";
import { Localization } from "./pages/Localization";
import { Mapping } from "./pages/Mapping";
import { Recordings } from "./pages/Recordings";
import { cx } from "./util";

const VIEWS: Record<PageId, ComponentType> = { dashboard: Dashboard, mapping: Mapping, localization: Localization, recordings: Recordings };

function pageFromHash(): PageId {
  const h = window.location.hash.replace(/^#\/?/, "") as PageId;
  return PAGES.includes(h) ? h : "dashboard";
}

export default function App() {
  const { offline } = useApp();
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

  const Page = VIEWS[page];
  return (
    <div className="min-h-screen xl:flex">
      <Sidebar page={page} open={expanded || hovered} mobileOpen={mobileOpen} onHover={setHovered} onNavigate={() => setMobileOpen(false)} />
      {mobileOpen && <div className="fixed inset-0 z-40 bg-gray-900/50 xl:hidden" onClick={() => setMobileOpen(false)} />}
      <div className={cx("min-w-0 flex-1 transition-all duration-300 ease-in-out", expanded ? "xl:ml-[290px]" : "xl:ml-[90px]")}>
        <Header onToggle={() => (window.innerWidth >= 1280 ? setExpanded((e) => !e) : setMobileOpen((o) => !o))} />
        <main className="mx-auto max-w-(--breakpoint-2xl) p-4 md:p-6">
          {offline && (
            <Alert variant="error" title="X2 On-Prem is not answering" className="mb-6">
              <span className="flex items-center gap-2">
                <WifiOff className="h-4 w-4" /> Start it again with Start-OnPrem.bat - this page reconnects by itself.
              </span>
            </Alert>
          )}
          <Page />
        </main>
      </div>
      <ConfirmHost />
      <AskHost />
      <Toasts />
    </div>
  );
}
