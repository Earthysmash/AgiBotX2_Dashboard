import "@fontsource/outfit/300.css";
import "@fontsource/outfit/400.css";
import "@fontsource/outfit/500.css";
import "@fontsource/outfit/600.css";
import "@fontsource/outfit/700.css";
import "./index.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { AppProvider } from "./context";
import { D1Provider } from "./d1";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppProvider>
      <D1Provider>
        <App />
      </D1Provider>
    </AppProvider>
  </StrictMode>,
);
