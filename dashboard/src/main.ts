import { mountDashboard } from "./app.ts";
import "./styles.css";
import "./benchmarks.css";
import "./pipeline.css";

const fonts = document.getElementById("google-fonts") as HTMLLinkElement | null;
if (fonts) {
  if (fonts.sheet) fonts.media = "all";
  else fonts.addEventListener("load", () => { fonts.media = "all"; }, { once: true });
}

const root = document.getElementById("app");
if (root) mountDashboard({ root, base: new URL("./data/", document.baseURI) });
