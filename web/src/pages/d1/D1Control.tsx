import { ExternalLink, Gamepad2 } from "lucide-react";
import { Alert, Card, Empty, PageHeader } from "../../components/ui";
import { useD1 } from "../../d1";

/** The D1's own control panel (d1\dashboard.html), shown unchanged: follow, teleop, stand-up, special actions. */
export function D1Control() {
  const { up, url } = useD1();
  return (
    <>
      <PageHeader title="D1 Control">
        <a href={url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-theme-sm font-medium text-brand-500 hover:text-brand-600">
          Open in its own tab <ExternalLink className="h-4 w-4" />
        </a>
      </PageHeader>
      <Alert variant="info" title="This is your D1 control panel, unchanged" className="mb-4">
        Follow / Teleop, Enable, Stand up, special actions and keyboard keys (W/S, A/D, Q/E, Space, U, T, C, J, B) work exactly as before —
        click inside the panel first so it has the keyboard. Leaving the panel releases the keys (zero velocity). The red STOP in the top bar also stops the D1.
        Keep the physical remote stop with the operator.
      </Alert>
      {up ? (
        <Card className="overflow-hidden">
          <iframe title="D1 control panel" src={`${url}/`} className="block h-[calc(100vh-260px)] min-h-[640px] w-full bg-[#0a101b]" />
        </Card>
      ) : (
        <Card className="p-6">
          <Empty icon={<Gamepad2 className="h-6 w-6" />} title="The D1 server is not running">
            Start it in D1 → Setup; the control panel appears here.
          </Empty>
        </Card>
      )}
    </>
  );
}
