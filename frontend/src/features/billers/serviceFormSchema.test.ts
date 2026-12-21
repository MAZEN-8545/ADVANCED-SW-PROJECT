import { describe, expect, it } from 'vitest';
import type { CatalogService } from '@/types/api';
import {
  buildInquiryRequest,
  buildServiceFormSchema,
  defaultPaymentFormValues,
} from './serviceFormSchema';

const fixedBillService: CatalogService = {
  public_id: 'electroco-prepaid',
  name: 'Prepaid electricity',
  identifier_field: 'meter_number',
  min_amount: '10.00',
  max_amount: '5000.00',
  customer_sets_amount: false,
  input_fields: [
    {
      name: 'meter_number',
      label: 'Meter number',
      display_order: 1,
      is_required: true,
      validation_pattern: '^[0-9]{6}$',
    },
    {
      name: 'nickname',
      label: 'Nickname',
      display_order: 2,
      is_required: false,
      validation_pattern: null,
    },
  ],
};

const topUpService: CatalogService = {
  public_id: 'topupnet-mobile',
  name: 'Mobile top-up',
  identifier_field: 'phone_number',
  min_amount: '10.00',
  max_amount: '500.00',
  customer_sets_amount: true,
  input_fields: [
    {
      name: 'phone_number',
      label: 'Phone number',
      display_order: 1,
      is_required: true,
      validation_pattern: '^01[0-9]{9}$',
    },
  ],
};

describe('service form schema', () => {
  it('enforces required fields and catalog regex validation', () => {
    const schema = buildServiceFormSchema(fixedBillService);
    expect(schema.safeParse({ fields: { meter_number: '', nickname: '' }, amount: '' }).success).toBe(false);
    expect(schema.safeParse({ fields: { meter_number: '123', nickname: '' }, amount: '' }).success).toBe(false);
    expect(schema.safeParse({ fields: { meter_number: '123456', nickname: '' }, amount: '' }).success).toBe(true);
    expect(schema.safeParse({ fields: { meter_number: '123456', nickname: 'home' }, amount: '' }).success).toBe(true);
  });

  it('validates customer-entered amounts against min/max', () => {
    const schema = buildServiceFormSchema(topUpService);
    expect(schema.safeParse({ fields: { phone_number: '01000000001' }, amount: '9.99' }).success).toBe(false);
    expect(schema.safeParse({ fields: { phone_number: '01000000001' }, amount: '500.01' }).success).toBe(false);
    expect(schema.safeParse({ fields: { phone_number: '01000000001' }, amount: '50' }).success).toBe(true);
  });

  it('builds inquiry requests according to backend rules', () => {
    const fixedValues = defaultPaymentFormValues(fixedBillService);
    fixedValues.fields.meter_number = ' 123456 ';
    expect(buildInquiryRequest(fixedBillService, fixedValues)).toEqual({
      service_id: 'electroco-prepaid',
      fields: { meter_number: '123456' },
    });

    const amountValues = { fields: { phone_number: ' 01000000001 ' }, amount: '50' };
    expect(buildInquiryRequest(topUpService, amountValues)).toEqual({
      service_id: 'topupnet-mobile',
      fields: { phone_number: '01000000001' },
      amount: '50.00',
    });
  });
});
