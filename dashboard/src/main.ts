import { mountDashboard } from "./app.ts";
import "./styles.css";
import "./benchmarks.css";
import "./pipeline.css";

const root = document.getElementById("app");
if (root) mountDashboard({ root, base: new URL("./data/", document.baseURI) });
