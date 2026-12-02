import { mergeMessages } from "./merge";
import base from "./base/it";
import overrides from "./overrides/it";

export default mergeMessages(base, overrides);
