import "@fontsource/barlow/400.css";
import "@fontsource/barlow/500.css";
import "@fontsource/barlow/600.css";
import "./estilo.css";
import { render } from "preact";
import { App } from "./App";

render(<App />, document.getElementById("app")!);
