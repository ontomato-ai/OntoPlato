// E2E probe: read one business row by id with a minimal DSL.
import { api } from "./e2e-client.mjs";

const [className, id, ...fields] = process.argv.slice(2);
if (!className || !id) {
  console.error("usage: node e2e-row.mjs <className> <id> [field...]");
  process.exit(1);
}

const wanted = fields.length > 0 ? fields : ["id", "current_node", "status"];

const dsl = {
  problem: `read ${className}`,
  answer: {
    steps: [
      {
        graph: {
          patterns: [
            {
              objects: [
                {
                  idx: 0,
                  variable: "x",
                  class: className,
                  conditions: {
                    properties: {
                      operator: "logic",
                      or: [{ field: "id", operator: "=", value: id }],
                    },
                  },
                },
              ],
            },
          ],
          pattern_logic: "and",
        },
        output: {
          to_user: true,
          fields: wanted.map((field) => ({ as: field, variable: "x", field })),
        },
      },
    ],
  },
};

const result = await api("/dsl/executeV1", dsl, "test");
const rows = result?.[0]?.answer ?? result;
console.log(JSON.stringify(rows, null, 1));
