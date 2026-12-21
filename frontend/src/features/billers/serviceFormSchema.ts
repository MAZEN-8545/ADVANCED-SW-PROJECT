import { z } from 'zod';
import { normalizeMoneyInput, validateMoneyInput } from '@/lib/money';
import type { CatalogService, InquiryRequest } from '@/types/api';

export interface PaymentFormValues {
  fields: Record<string, string>;
  amount: string;
}

function compilePattern(pattern: string | null): RegExp | null {
  if (!pattern) return null;
  try {
    return new RegExp(pattern);
  } catch {
    return null;
  }
}

export function buildServiceFormSchema(service: CatalogService) {
  const fieldShape: Record<string, z.ZodType<string>> = {};
  for (const field of service.input_fields) {
    const regex = compilePattern(field.validation_pattern);
    let schema: z.ZodType<string> = z.string();
    if (field.is_required) {
      schema = schema.refine((value) => value.trim().length > 0, {
        message: `${field.label} is required`,
      });
    }
    if (regex) {
      schema = schema.refine(
        (value) => value.trim().length === 0 || regex.test(value.trim()),
        { message: `${field.label} has an invalid format` },
      );
    }
    fieldShape[field.name] = schema;
  }

  let amountSchema: z.ZodTypeAny = z.string().optional();
  if (service.customer_sets_amount) {
    amountSchema = z.string().superRefine((value, ctx) => {
      const error = validateMoneyInput(value, {
        min: service.min_amount,
        max: service.max_amount,
      });
      if (error) {
        ctx.addIssue({ code: z.ZodIssueCode.custom, message: error });
      }
    });
  }

  return z.object({
    fields: z.object(fieldShape),
    amount: amountSchema,
  });
}

export function defaultPaymentFormValues(service: CatalogService): PaymentFormValues {
  return {
    fields: Object.fromEntries(service.input_fields.map((field) => [field.name, ''])),
    amount: '',
  };
}

export function buildInquiryRequest(
  service: CatalogService,
  values: PaymentFormValues,
): InquiryRequest {
  const fields: Record<string, string> = {};
  for (const field of service.input_fields) {
    const value = (values.fields[field.name] ?? '').trim();
    if (value) {
      fields[field.name] = value;
    }
  }
  const request: InquiryRequest = {
    service_id: service.public_id,
    fields,
  };
  if (service.customer_sets_amount) {
    request.amount = normalizeMoneyInput(values.amount);
  }
  return request;
}
