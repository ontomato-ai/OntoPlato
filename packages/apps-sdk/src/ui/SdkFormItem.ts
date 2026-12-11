import {
  computed,
  defineComponent,
  h,
  inject,
  onBeforeUnmount,
  onMounted,
  onUpdated,
  ref,
  watch,
  type InjectionKey,
  type PropType,
  type Ref,
  type Slots,
} from "vue";
import { useI18n } from "vue-i18n";
import { ElFormItem } from "element-plus/es/components/form/index";

export interface SdkFormStateContext {
  readonly submitted: Readonly<Ref<boolean>>;
}

export const sdkFormStateKey: InjectionKey<SdkFormStateContext> = Symbol("sdk-form-state");

export type SdkFormValidationParams = Readonly<Record<string, string | number>>;

interface ValidationRuleEntry {
  readonly key: string;
  readonly fallback: string;
  readonly paramKey?: "max" | "min";
  readonly genericKey?: string;
  readonly genericFallback?: string;
}

const VALIDATION_CODE_ALIASES: Readonly<Record<string, string>> = {
  max_length: "value_too_long",
  too_long: "value_too_long",
  min_length: "value_too_short",
  too_short: "value_too_short",
  duplicate: "already_exists",
  pattern: "invalid_format",
  range: "out_of_range",
};

const VALIDATION_CODE_MAP: Readonly<Record<string, ValidationRuleEntry>> = {
  required: {
    key: "platform.validationRequired",
    fallback: "This field is required.",
  },
  value_too_long: {
    key: "platform.validationValueTooLong",
    fallback: "Must be at most {max} characters.",
    paramKey: "max",
    genericKey: "platform.validationValueTooLongGeneric",
    genericFallback: "Exceeds the maximum allowed length.",
  },
  value_too_short: {
    key: "platform.validationValueTooShort",
    fallback: "Must be at least {min} characters.",
    paramKey: "min",
    genericKey: "platform.validationValueTooShortGeneric",
    genericFallback: "Below the minimum required length.",
  },
  invalid_format: {
    key: "platform.validationInvalidFormat",
    fallback: "Invalid format.",
  },
  already_exists: {
    key: "platform.validationAlreadyExists",
    fallback: "Already exists.",
  },
  out_of_range: {
    key: "platform.validationOutOfRange",
    fallback: "Value is out of range.",
  },
  invalid_number: {
    key: "platform.validationInvalidNumber",
    fallback: "Must be a valid number.",
  },
  invalid_time: {
    key: "platform.validationInvalidTime",
    fallback: "Must be a valid time.",
  },
  invalid_option: {
    key: "platform.validationInvalidOption",
    fallback: "Please select a valid option.",
  },
  invalid_array: {
    key: "platform.validationInvalidArray",
    fallback: "Must be a valid list.",
  },
  invalid_object: {
    key: "platform.validationInvalidObject",
    fallback: "Must be a valid object.",
  },
  target_unavailable: {
    key: "platform.validationTargetUnavailable",
    fallback: "The selected target is unavailable.",
  },
};

function normalizeValidationCode(raw: string): string | null {
  const key = raw.trim().toLowerCase();
  if (!key) return null;
  const canonical = VALIDATION_CODE_ALIASES[key] ?? key;
  return Object.hasOwn(VALIDATION_CODE_MAP, canonical) ? canonical : null;
}

function interpolateFallback(template: string, params?: SdkFormValidationParams): string {
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (_match, name: string) =>
    Object.hasOwn(params, name) ? String(params[name]) : `{${name}}`,
  );
}

/**
 * Translates a canonical validation error code into the active locale.
 * Returns `undefined` when `code` is not a known standard validation code.
 */
export function resolveFormValidationCode(
  code: string | undefined,
  params: SdkFormValidationParams | undefined,
  translate: (key: string, named?: SdkFormValidationParams) => string | null,
): string | undefined {
  if (!code) return undefined;
  const canonical = normalizeValidationCode(code);
  if (!canonical) return undefined;
  const entry = VALIDATION_CODE_MAP[canonical]!;
  if (entry.paramKey && (params?.[entry.paramKey] === undefined || params[entry.paramKey] === "")) {
    const genericKey = entry.genericKey ?? entry.key;
    const genericFallback = entry.genericFallback ?? entry.fallback;
    return translate(genericKey) ?? genericFallback;
  }
  return translate(entry.key, params) ?? interpolateFallback(entry.fallback, params);
}

interface InnerFormItemInstance {
  $el?: unknown;
  validate?: (...args: unknown[]) => unknown;
  resetField?: () => void;
  clearValidate?: () => void;
  validateState?: string;
  validateMessage?: string;
}

const TEXT_INPUT_TYPES = new Set(["", "text", "search", "url", "tel", "email", "password"]);
const CONTRACT_MAXLENGTH_ATTR = "data-sdk-contract-maxlength";

function forwardSlots(slots: Slots): Record<string, (...args: unknown[]) => unknown> {
  const forwarded: Record<string, (...args: unknown[]) => unknown> = {};
  for (const name of Object.keys(slots)) {
    const slot = slots[name];
    if (typeof slot === "function") forwarded[name] = (...args) => slot(...args);
  }
  return forwarded;
}

function chainListeners(
  first: unknown,
  second: (...args: unknown[]) => void,
): (...args: unknown[]) => void {
  return (...args: unknown[]) => {
    if (typeof first === "function") {
      first(...args);
    } else if (Array.isArray(first)) {
      for (const listener of first) {
        if (typeof listener === "function") listener(...args);
      }
    }
    second(...args);
  };
}

/**
 * Thin SDK wrapper over `ElFormItem` that owns platform-wide field validation presentation rules:
 * 1. Suppresses validation errors until the field is touched or its form has been submitted.
 * 2. Renders errors in normal flow below the field (`sdk-form-item`), wrapping without overlapping the next field.
 * 3. Propagates contract `maxLength` to nested text inputs / textareas when they do not declare their own limit.
 * 4. Translates canonical validation error codes across all 8 supported platform locales.
 */
export const SdkFormItem = defineComponent({
  name: "SdkFormItem",
  inheritAttrs: false,
  props: {
    error: {
      type: String,
      default: undefined,
    },
    errorCode: {
      type: String,
      default: undefined,
    },
    errorParams: {
      type: Object as PropType<SdkFormValidationParams>,
      default: undefined,
    },
    maxLength: {
      type: Number,
      default: undefined,
    },
    touched: {
      type: Boolean as PropType<boolean | undefined>,
      default: undefined,
    },
    submitted: {
      type: Boolean as PropType<boolean | undefined>,
      default: undefined,
    },
    /** Allows pre-existing owner diagnostics (e.g. loaded edit-record or read failures) to display before user touch. */
    diagnostic: {
      type: Boolean,
      default: false,
    },
    showMessage: {
      type: Boolean,
      default: true,
    },
  },
  setup(props, { attrs, slots, expose }) {
    const injectedFormState = inject(sdkFormStateKey, null);
    const innerRef = ref<InnerFormItemInstance | null>(null);
    const localTouched = ref(false);
    const localSubmitted = ref(false);
    let attachedForm: HTMLFormElement | null = null;

    const i18n = (() => {
      try {
        return useI18n();
      } catch {
        return null;
      }
    })();

    function translate(key: string, named?: SdkFormValidationParams): string | null {
      if (!i18n || !i18n.te(key)) return null;
      return named ? i18n.t(key, named) : i18n.t(key);
    }

    const effectiveParams = computed<SdkFormValidationParams | undefined>(() => {
      const hasContractMax = typeof props.maxLength === "number" && Number.isFinite(props.maxLength) && props.maxLength > 0;
      if (!props.errorParams && !hasContractMax) return undefined;
      return {
        ...(hasContractMax ? { max: Math.floor(props.maxLength!) } : {}),
        ...(props.errorParams ?? {}),
      };
    });

    const isSubmitted = computed(
      () => props.submitted === true || injectedFormState?.submitted.value === true || localSubmitted.value,
    );
    const isTouched = computed(() => (props.touched !== undefined ? props.touched : localTouched.value));
    const isErrorVisible = computed(() => props.diagnostic || isSubmitted.value || isTouched.value);

    const resolvedError = computed<string | undefined>(() => {
      const rawError = typeof props.error === "string" ? props.error.trim() : "";
      if (rawError) {
        // When the caller passes a bare standard validation code in `error`, localize it directly.
        const localized = resolveFormValidationCode(rawError, effectiveParams.value, translate);
        return localized ?? rawError;
      }
      if (props.errorCode) {
        return resolveFormValidationCode(props.errorCode, effectiveParams.value, translate) ?? props.errorCode;
      }
      return undefined;
    });

    const visibleError = computed<string | undefined>(() =>
      isErrorVisible.value ? resolvedError.value : undefined,
    );

    function rootElement(): HTMLElement | null {
      const el = innerRef.value?.$el;
      return el instanceof HTMLElement ? el : null;
    }

    function applyContractMaxLength(): void {
      const root = rootElement();
      if (!root) return;
      const limit =
        typeof props.maxLength === "number" && Number.isFinite(props.maxLength) && props.maxLength > 0
          ? Math.floor(props.maxLength)
          : null;
      const controls = root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>("input, textarea");
      for (const control of controls) {
        if (control instanceof HTMLInputElement) {
          const type = (control.getAttribute("type") ?? "").trim().toLowerCase();
          if (!TEXT_INPUT_TYPES.has(type)) continue;
        }
        const owned = control.getAttribute(CONTRACT_MAXLENGTH_ATTR) === "true";
        if (limit !== null) {
          if (!control.hasAttribute("maxlength") || owned) {
            control.setAttribute("maxlength", String(limit));
            control.setAttribute(CONTRACT_MAXLENGTH_ATTR, "true");
          }
        } else if (owned) {
          control.removeAttribute("maxlength");
          control.removeAttribute(CONTRACT_MAXLENGTH_ATTR);
        }
      }
    }

    function handleFormSubmit(): void {
      localSubmitted.value = true;
    }

    function syncFormSubmitListener(): void {
      const form = rootElement()?.closest("form") ?? null;
      if (form === attachedForm) return;
      if (attachedForm) {
        attachedForm.removeEventListener("submit", handleFormSubmit, true);
      }
      attachedForm = form;
      if (attachedForm) {
        attachedForm.addEventListener("submit", handleFormSubmit, true);
      }
    }

    onMounted(() => {
      syncFormSubmitListener();
      applyContractMaxLength();
    });

    onUpdated(() => {
      syncFormSubmitListener();
      applyContractMaxLength();
    });

    watch(
      () => props.maxLength,
      () => applyContractMaxLength(),
    );

    onBeforeUnmount(() => {
      if (attachedForm) {
        attachedForm.removeEventListener("submit", handleFormSubmit, true);
        attachedForm = null;
      }
    });

    function markTouched(): void {
      localTouched.value = true;
    }

    expose({
      validate: (...args: unknown[]) => {
        localSubmitted.value = true;
        return innerRef.value?.validate?.(...args);
      },
      resetField: () => {
        localTouched.value = false;
        localSubmitted.value = false;
        innerRef.value?.resetField?.();
      },
      clearValidate: () => {
        innerRef.value?.clearValidate?.();
      },
      validateState: computed(() => (isErrorVisible.value ? innerRef.value?.validateState ?? "" : "")),
      validateMessage: computed(() => (isErrorVisible.value ? innerRef.value?.validateMessage ?? "" : "")),
    });

    return () => {
      const forwarded: Record<string, unknown> = { ...attrs };
      const existingClass = forwarded.class;
      forwarded.class = existingClass ? ["sdk-form-item", existingClass] : "sdk-form-item";
      forwarded.onFocusout = chainListeners(forwarded.onFocusout, markTouched);
      forwarded.onInput = chainListeners(forwarded.onInput, markTouched);
      forwarded.onChange = chainListeners(forwarded.onChange, markTouched);
      const hasRules = forwarded.rules !== undefined || forwarded.prop !== undefined;
      return h(
        ElFormItem,
        {
          ...forwarded,
          ref: innerRef,
          error: visibleError.value,
          showMessage: props.showMessage && (!hasRules || isErrorVisible.value),
        },
        forwardSlots(slots),
      );
    };
  },
});
