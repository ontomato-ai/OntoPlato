import { defineComponent, h } from "vue";

const makeIcon = (name, paths) =>
  defineComponent({
    name,
    setup(_, { attrs }) {
      return () =>
        h(
          "svg",
          {
            viewBox: "0 0 16 16",
            width: "14",
            height: "14",
            fill: "none",
            stroke: "currentColor",
            "stroke-width": "1.5",
            "stroke-linecap": "round",
            "stroke-linejoin": "round",
            "aria-hidden": "true",
            ...attrs,
          },
          paths.map((d) => h("path", { d })),
        );
    },
  });

export const WarningOutlined = makeIcon("WarningOutlined", ["M8 2.2 14 13H2z", "M8 6.2v3.2", "M8 11.4h.01"]);
export const BorderOuterOutlined = makeIcon("BorderOuterOutlined", ["M2.5 2.5h11v11h-11z", "M8 2.5v11", "M2.5 8h11"]);
export const DeleteOutlined = makeIcon("DeleteOutlined", ["M3 4.5h10", "M6 4.5V3h4v1.5", "M4.5 4.5l.6 9h5.8l.6-9"]);
export const PlusOutlined = makeIcon("PlusOutlined", ["M8 3v10", "M3 8h10"]);
export const MinusOutlined = makeIcon("MinusOutlined", ["M3 8h10"]);
export const ReloadOutlined = makeIcon("ReloadOutlined", ["M13 8a5 5 0 1 1-1.5-3.6", "M13 3v3h-3"]);
export const CloudUploadOutlined = makeIcon("CloudUploadOutlined", ["M4.5 11.5h7.2a2.6 2.6 0 0 0 .3-5.2A3.6 3.6 0 0 0 5 5.4a2.8 2.8 0 0 0-.5 6.1", "M8 13V7.5", "M5.8 9.6 8 7.4l2.2 2.2"]);
export const SelectOutlined = makeIcon("SelectOutlined", ["M3 3l4.2 10 1.6-4.2L13 7.2z"]);
