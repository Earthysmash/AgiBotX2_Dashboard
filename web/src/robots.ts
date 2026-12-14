// The robots this console can work with. One is selected at a time (saved on the PC, /api/robot);
// the sidebar, the top bar and the pages follow the selected robot.
import { Bot, Dog } from "lucide-react";
import { useCallback } from "react";
import { send, type RobotId } from "./api";
import { errorToast, useApp } from "./context";

export const ROBOTS: Record<RobotId, { name: string; short: string; tagline: string; role: string; home: string; Icon: typeof Bot }> = {
  x2: { name: "AgiBot X2 Ultra", short: "X2 Ultra", tagline: "Reception robot", role: "Reception · SLAM · navigation", home: "dashboard", Icon: Bot },
  d1: { name: "AgiBot D1 EDU", short: "D1 EDU", tagline: "Follow & camera watch", role: "Camera watch · follow · teleop", home: "d1", Icon: Dog },
};
export const ROBOT_IDS: RobotId[] = ["x2", "d1"];

/** Switch the console to another robot, then open that robot's dashboard. The server refuses while the
 *  X2 is navigating or the D1 has motion enabled, and the notification says why. */
export function useSwitchRobot() {
  const { state, refresh, notify } = useApp();
  return useCallback(
    async (to: RobotId) => {
      if (state?.robot === to) {
        window.location.hash = `#/${ROBOTS[to].home}`;
        return;
      }
      try {
        const r = await send("POST", "/api/robot", { robot: to });
        notify("success", { title: r.message, reason: `Showing the ${ROBOTS[to].short} pages (${ROBOTS[to].role}).` });
        refresh();
        window.location.hash = `#/${ROBOTS[to].home}`;
      } catch (e) {
        notify("error", errorToast(e, "Couldn't switch robots"));
      }
    },
    [state?.robot, refresh, notify],
  );
}
