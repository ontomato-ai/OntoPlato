import { z } from "zod";
import {
  PERSONAL_BOARDS_PATH,
  personalBoardsResponseSchema,
  type PersonalBoardPinInput,
  type PersonalBoardPinResult,
  type PersonalBoardSavePanelInput,
  type PersonalBoardsResponse,
  type PersonalBoardSummary,
} from "@ontomato/contracts/platform-home";
import { panelDefinitionContentSchema, productProjectionInputSchema } from "@ontomato/contracts/product-panels";
import { nodeApiGet, nodeApiPut } from "@ontomato/platform-core";

/**
 * Runs the registered `personalBoards.pin` operation as the signed-in reader. Only a host that holds a conversation's
 * registered operation port can supply it (the workbench's conversation panel); a pin never goes through a bare endpoint.
 * Resolves `null` when the reader cancelled the platform's confirmation.
 */
export type PinToBoard = (input: PersonalBoardPinInput) => Promise<PersonalBoardPinResult | null>;

/** Runs the registered `personalBoards.savePanel` operation as the signed-in reader; `null` when they cancelled. */
export type SavePersonalBoardPanel = (input: PersonalBoardSavePanelInput) => Promise<{ panelId: string; revision: number } | null>;

/** The reader's personal board tabs in their order, with the selected one. */
export async function readPersonalBoards(): Promise<PersonalBoardsResponse> {
  return personalBoardsResponseSchema.parse(await nodeApiGet(PERSONAL_BOARDS_PATH));
}

/**
 * Remembers the tab the reader opened as their selected board (the default target of a pin without a target). Only the
 * selection changes: the tab order is sent back as the server holds it. A board that is not one of the reader's tabs
 * is left alone.
 */
export async function selectPersonalBoard(panelId: string): Promise<boolean> {
  const current = await readPersonalBoards();
  if (current.selectedPanelId === panelId || !current.boards.some((board) => board.panelId === panelId)) return false;
  personalBoardsResponseSchema.parse(await nodeApiPut(PERSONAL_BOARDS_PATH, {
    panelIds: current.boards.map((board) => board.panelId),
    selectedPanelId: panelId,
  }));
  return true;
}

/** A board a pin may append to: a standard layout the reader can edit and still open. */
export function acceptsPins(board: PersonalBoardSummary): boolean {
  return board.available && board.editable && board.layoutKind === "standard";
}

/**
 * `GET /platform/home/boards/:panelId/source`: one personal board's stored source, its revision and its personal
 * projections, readable only by an interactive login. It is what an agent turn gets to edit and what a candidate's
 * `expectedRevision` is checked against.
 */
export const personalBoardSourceSchema = panelDefinitionContentSchema.extend({
  panelId: z.string().min(1),
  name: z.string(),
  revision: z.number().int().positive(),
  projections: z.array(z.object({
    id: z.string().min(1),
    revision: z.number().int().positive(),
    definition: productProjectionInputSchema,
  }).passthrough()),
}).passthrough();
export type PersonalBoardSource = z.infer<typeof personalBoardSourceSchema>;

export async function readPersonalBoardSource(panelId: string): Promise<PersonalBoardSource> {
  return personalBoardSourceSchema.parse(await nodeApiGet(`${PERSONAL_BOARDS_PATH}/${encodeURIComponent(panelId)}/source`));
}
