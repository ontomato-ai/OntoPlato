import { sdkGenericPanelReadResultShapes as sdkResults } from "../panel-operations";
import {
  ADD_FAVORITE, ATTACH_PERSONAL_BOARD, CREATE_PERSONAL_BOARD, DELETE_PERSONAL_BOARD, DETACH_PERSONAL_BOARD, FAVORITE,
  MOVE_FAVORITE, PERSONAL_BOARD, PIN_TO_PERSONAL_BOARD, PROMOTE_PERSONAL_BOARD_TO_APP, RECENT_VISIT, REMOVE_FAVORITE,
  RENAME_PERSONAL_BOARD, SAVE_PERSONAL_BOARD_PANEL,
} from "../platform-object-identifiers";
import { describeType, type OwnerObjectDeclaration } from "../platform-read-declarations";

export const workspaceTypes: Readonly<Record<string, OwnerObjectDeclaration>> = {
  [FAVORITE]: {
    ...describeType("favorite"),
    reads: {
      list: {
        source: "type",
        parameterMode: "fixed",
        params: { targetGroup: "favoriteTargetGroup" },
        result: sdkResults.panelRecordList,
        outputs: {
          openPath: { kind: "scalar", type: "string" },
          favorited: { kind: "scalar", type: "boolean" },
          canMoveUp: { kind: "scalar", type: "boolean" },
          canMoveDown: { kind: "scalar", type: "boolean" },
          unavailable: { kind: "scalar", type: "boolean" },
        },
      },
      status: {
        source: "type",
        parameterMode: "fixed",
        params: { object: "graphNode", objectType: "keyword", primaryKey: "keyword" },
        result: sdkResults.panelRecord,
        outputs: {
          favorited: { kind: "scalar", type: "boolean" },
          className: { kind: "scalar", type: "string" },
          primaryKey: { kind: "scalar", type: "string" },
        },
      },
    },
    operations: [ADD_FAVORITE, REMOVE_FAVORITE, MOVE_FAVORITE],
  },
  [PERSONAL_BOARD]: {
    ...describeType("personalBoard"),
    reads: {
      list: {
        source: "type",
        parameterMode: "fixed",
        params: {},
        result: sdkResults.panelRecordList,
        meaning: "The caller's own personal board tabs in their order; each row's primary key is the board's panel ID and its title is the panel name.",
        outputs: {
          openPath: { kind: "scalar", type: "string" },
          scope: { kind: "scalar", type: "string" },
          layoutKind: { kind: "scalar", type: "string" },
          selected: { kind: "scalar", type: "boolean" },
          editable: { kind: "scalar", type: "boolean" },
          available: { kind: "scalar", type: "boolean" },
        },
      },
    },
    operations: [
      PIN_TO_PERSONAL_BOARD, CREATE_PERSONAL_BOARD, RENAME_PERSONAL_BOARD, ATTACH_PERSONAL_BOARD, DETACH_PERSONAL_BOARD,
      DELETE_PERSONAL_BOARD, SAVE_PERSONAL_BOARD_PANEL, PROMOTE_PERSONAL_BOARD_TO_APP,
    ],
  },
  [RECENT_VISIT]: {
    ...describeType("recentVisit"),
    reads: {
      list: {
        source: "type",
        parameterMode: "fixed",
        params: { limit: "size" },
        result: sdkResults.panelRecordList,
        outputs: {
          openPath: { kind: "scalar", type: "string" },
        },
      },
    },
  },
};
