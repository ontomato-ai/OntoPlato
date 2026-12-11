import {
  computed,
  defineComponent,
  h,
  ref,
  type PropType,
  type Slots,
} from "vue";
import { ElFormItem } from "element-plus/es/components/form/index";

interface InnerFormItemInstance {
  validate?: (...args: unknown[]) => unknown;
  resetField?: () => void;
  clearValidate?: () => void;
  validateState?: string;
  validateMessage?: string;
}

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
 * Thin SDK wrapper over `ElFormItem` that owns platform-wide field validation presentation:
 * 1. Suppresses validation errors until the field is touched or its form has been submitted.
 * 2. Applies `sdk-form-item` so errors render in normal flow below the field without overlapping the next field.
 */
export const SdkFormItem = defineComponent({
  name: "SdkFormItem",
  inheritAttrs: false,
  props: {
    error: {
      type: String,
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
    showMessage: {
      type: Boolean,
      default: true,
    },
  },
  setup(props, { attrs, slots, expose }) {
    const innerRef = ref<InnerFormItemInstance | null>(null);
    const localTouched = ref(false);
    const localSubmitted = ref(false);

    const isTouched = computed(() => (props.touched !== undefined ? props.touched : localTouched.value));
    const isSubmitted = computed(() => props.submitted === true || localSubmitted.value);
    const isErrorVisible = computed(() => isSubmitted.value || isTouched.value);
    const visibleError = computed<string | undefined>(() => {
      if (!isErrorVisible.value) return undefined;
      const trimmed = typeof props.error === "string" ? props.error.trim() : "";
      return trimmed || undefined;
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
