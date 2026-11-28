import { mountDashboard } from "./app.ts";
import "./styles.css";

const root = document.getElementById("app");
if (root) mountDashboard({ root, base: new URL("./data/", document.baseURI) });
