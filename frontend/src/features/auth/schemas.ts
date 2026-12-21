import { z } from 'zod';

export const EGYPTIAN_MOBILE_REGEX = /^01[0125][0-9]{8}$/;
export const EGYPTIAN_MOBILE_MESSAGE =
  'Enter a valid Egyptian mobile number: 11 digits starting with 010, 011, 012, or 015.';

const phoneNumberSchema = z.string().regex(EGYPTIAN_MOBILE_REGEX, EGYPTIAN_MOBILE_MESSAGE);

const loginPasswordSchema = z
  .string()
  .min(1, 'Password is required')
  .max(128, 'Password must be at most 128 characters');

export const loginSchema = z.object({
  phone_number: phoneNumberSchema,
  password: loginPasswordSchema,
});

export type LoginFormValues = z.infer<typeof loginSchema>;

export const registerSchema = z.object({
  display_name: z
    .string()
    .trim()
    .min(1, 'Full name is required')
    .max(100, 'Full name must be at most 100 characters'),
  phone_number: phoneNumberSchema,
  password: z
    .string()
    .min(8, 'Password must be at least 8 characters')
    .max(128, 'Password must be at most 128 characters'),
  email: z
    .string()
    .trim()
    .max(120, 'Email must be at most 120 characters')
    .refine((value) => value === '' || /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value), {
      message: 'Enter a valid email address',
    }),
});

export type RegisterFormValues = z.infer<typeof registerSchema>;
