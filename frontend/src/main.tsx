import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { ExpertiseProvider } from "./expertise";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ExpertiseProvider>
      <App />
    </ExpertiseProvider>
  </React.StrictMode>,
);
