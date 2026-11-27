export type AuthSession =
  | { state: 'anonymous'; profile_complete: null }
  | { state: 'authenticated'; profile_complete: boolean }

export type FlowReceipt = {
  flow_id: string
  challenge_id: string
  expires_in: number
}

export type RecoveryContact =
  | { channel: 'email'; email: string }
  | { channel: 'sms'; phone_number: string }

export type VerificationContact =
  | { kind: 'registration'; email: string }
  | { kind: 'phone'; phone_number: string }
  | { kind: 'recovery'; contact: RecoveryContact }

export type FieldErrors = Record<string, string>
