import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { metricDescriptionSchema, metricOutputSchema } from "@ontomato/contracts/metric-view";
import type { ChartMetricReference } from "@ontomato/contracts/chart-data";
import { config } from "../../config/application";
import { backendPost, buildBackendHeaders, BackendResponseError, AuthFailedError } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";

function parseMetricResponse<T>(text: string, schema: z.ZodType<T>): T {
  try {
    return schema.parse(JSON.parse(text));
  } catch (error) {
    if (error instanceof z.ZodError || error instanceof SyntaxError)
      throw new HttpError(502, "Invalid response from the metric service", "INVALID_METRIC_RESPONSE");
    throw error;
  }
}

/** Metric calls carry the original user and domain; Java owns all metric rules. */
export class BoardMetricClient {
  constructor(readonly domainId: string, readonly credentials: AssistantCredentials) {}

  private async post<T>(path: string, body: unknown, schema: z.ZodType<T>): Promise<T> {
    try {
      const response = await backendPost(path, config.dataQuery.baseUrl.replace(/\/$/, "") + path, body, {
        headers: {
          ...buildBackendHeaders(this.credentials.token, undefined, this.credentials.locale, this.credentials.apiKey, this.credentials.headers),
          "X-Domain-Id": this.domainId,
        },
        retries: 1, errorDetailLimit: 16000,
      });
      return parseMetricResponse(response.text, schema);
    } catch (error) {
      if (error instanceof BackendResponseError || error instanceof AuthFailedError) {
        const code = error.status === 409 ? "METRIC_SPEC_CHANGED"
          : error.status === 404 ? "METRIC_UNAVAILABLE" : error.code;
        throw new HttpError(error.status, error.message, code);
      }
      throw error;
    }
  }

  async describe(id: string, bindingId?: string) {
    const metric = await this.post("/ontology/query/metrics/describe", { id }, metricDescriptionSchema);
    if (bindingId === undefined) return { metric };
    // The executable description supplies output columns; the metric owner supplies the selected binding.
    const definition = await this.post("/metricView/queryById", { id }, z.discriminatedUnion("success", [
      z.object({ success: z.literal(true), data: z.object({
        bindings: z.array(z.object({ id: z.string(), parameters: runtimeJsonObjectSchema })),
      }) }),
      z.object({ success: z.literal(false), message: z.string(), code: z.string().optional() }),
    ]));
    if (!definition.success) throw new HttpError(422, definition.message, definition.code);
    const binding = definition.data.bindings.find(candidate => candidate.id === bindingId);
    if (!binding) throw new HttpError(422, "Metric binding is unavailable", "METRIC_BINDING_UNAVAILABLE");
    return { metric, parameters: binding.parameters };
  }
  execute(query: ChartMetricReference, revision: string) {
    return this.post("/ontology/query/metrics/execute", {
      id: query.metricId, revision, parameters: query.parameters,
    }, metricOutputSchema);
  }
}
