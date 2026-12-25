import "./styles.css";
import { render } from "preact";
import { App, isPage } from "./app";
import { connect } from "./connect";
import { restoreTheme } from "./state";

restoreTheme();
const page = new URLSearchParams(location.search).get("page");
render(<App bridge={await connect()} start={isPage(page) ? page : "console"} />, document.body);
