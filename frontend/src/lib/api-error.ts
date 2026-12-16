/** Error thrown by the API layer (real or mock) so screens can react to the HTTP status. */
export class ApiError extends Error {
  readonly status: number;

  /** The backend's refusal code, when it sent one. */
  readonly code?: string;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.code = code;
    this.name = "ApiError";
    this.status = status;
  }
}

/** 409 from the field review endpoint: someone else changed the value since it was loaded. */
export function isEditConflict(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && error.code !== "second_review_in_progress";
}
