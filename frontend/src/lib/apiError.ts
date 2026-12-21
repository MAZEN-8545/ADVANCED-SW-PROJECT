import axios from 'axios';

export interface NormalizedApiError {
  status: number | null;
  message: string;
  /** Network failure, timeout, or server error where outcome may be unknown. */
  isUncertain: boolean;
  isNetworkError: boolean;
  isTimeout: boolean;
  detail: unknown;
}

interface ValidationIssue {
  loc?: unknown[];
  msg?: string;
}

function formatValidationDetail(detail: unknown[]): string {
  const messages = detail
    .map((item) => {
      if (!item || typeof item !== 'object') return null;
      const issue = item as ValidationIssue;
      const field = Array.isArray(issue.loc)
        ? issue.loc
            .filter((part) => part !== 'body' && part !== 'query' && part !== 'path')
            .map(String)
            .join('.')
        : '';
      const message = issue.msg ?? 'Invalid value';
      return field ? `${field}: ${message}` : message;
    })
    .filter((value): value is string => Boolean(value));
  return messages.length > 0 ? messages.join('. ') : 'Some fields are invalid';
}

function extractDetail(data: unknown): unknown {
  if (data && typeof data === 'object' && 'detail' in data) {
    return (data as { detail: unknown }).detail;
  }
  return undefined;
}

function messageFromStatus(status: number): string {
  switch (status) {
    case 400:
      return 'The request could not be processed.';
    case 401:
      return 'Your session is invalid or has expired. Please sign in again.';
    case 403:
      return 'You do not have permission to perform this action.';
    case 404:
      return 'The requested resource was not found.';
    case 409:
      return 'This request conflicts with the current state. Please refresh and try again.';
    case 402:
      return 'The card was declined.';
    case 422:
      return 'Please check the submitted details and try again.';
    case 503:
      return 'The PayLink service is temporarily unavailable.';
    default:
      return status >= 500
        ? 'The server returned an error. The outcome may be uncertain.'
        : 'Something went wrong. Please try again.';
  }
}

export function normalizeApiError(error: unknown): NormalizedApiError {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status ?? null;
    const isTimeout =
      error.code === 'ECONNABORTED' ||
      error.code === 'ETIMEDOUT' ||
      error.message.toLowerCase().includes('timeout');

    if (status === null) {
      const isNetworkError = !isTimeout && !error.response;
      return {
        status: null,
        message: isTimeout
          ? 'The request timed out before a response was received.'
          : isNetworkError
            ? 'Unable to reach PayLink. Check your connection and try again.'
            : 'The request failed before a response was received.',
        isUncertain: true,
        isNetworkError,
        isTimeout,
        detail: undefined,
      };
    }

    const detail = extractDetail(error.response?.data);
    let message: string;
    if (typeof detail === 'string' && detail.trim()) {
      message = detail;
    } else if (Array.isArray(detail)) {
      message = formatValidationDetail(detail);
    } else {
      message = messageFromStatus(status);
    }

    return {
      status,
      message,
      isUncertain: status >= 500,
      isNetworkError: false,
      isTimeout: false,
      detail,
    };
  }

  if (error instanceof Error) {
    return {
      status: null,
      message: error.message || 'Something went wrong. Please try again.',
      isUncertain: false,
      isNetworkError: false,
      isTimeout: false,
      detail: undefined,
    };
  }

  return {
    status: null,
    message: 'Something went wrong. Please try again.',
    isUncertain: false,
    isNetworkError: false,
    isTimeout: false,
    detail: undefined,
  };
}

export function getErrorMessage(error: unknown): string {
  return normalizeApiError(error).message;
}
