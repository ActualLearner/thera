import "./styles.css";
import { render } from "preact";
import { Chip } from "./chip-view";
import { connect } from "./connect";
import { restoreTheme } from "./state";

restoreTheme();
render(<Chip bridge={await connect()} />, document.body);
