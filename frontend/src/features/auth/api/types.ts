export type AuthSession =
  | { state: 'anonymous'; profile_complete: null }
  | { state: 'authenticated'; profile_complete: boolean }

export type QueuedReceipt = {
  challenge_id: string
  expires_in: number
}

export type FlowReceipt = QueuedReceipt & { flow_id: string }

export type RecoveryContact =
  | { channel: 'email'; email: string }
  | { channel: 'sms'; phone_number: string }

export type VerificationContact =
  | { kind: 'phone'; phone_number: string }
  | { kind: 'recovery'; contact: RecoveryContact }

export type FieldErrors = Record<string, string>


export type RecoveryOptions = { email_available: boolean; phone_available: boolean }
export type ProofReceipt = { proof: string; expires_in: number }
export type AccountProfile = {
  email: string | null
  phone_number: string | null
  has_verified_email: boolean
  has_verified_phone: boolean
  has_usable_password: boolean
}
