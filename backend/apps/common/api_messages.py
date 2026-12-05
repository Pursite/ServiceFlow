"""Safe API copy shared with the browser's offline error lookup."""

from django.utils.translation import gettext_lazy as _

MESSAGES = {
    "tickets_unavailable": _("Support tickets are temporarily unavailable."),
    "ticket_media_unavailable": _("The ticket image is temporarily unavailable."),
    "ticket_invalid_multipart": _("Send valid ticket form data."),
    "ticket_multipart_required": _("Send the ticket using multipart form data."),
    "owner_code_reused": _(
        "This authenticator code has already been used. Wait for the next code."
    ),
    "ticket_stale_assignment": _("The ticket assignment has changed. Refresh and try again."),
    "ticket_stale_revision": _("The ticket status has changed. Refresh and try again."),
    "ticket_closed": _("This ticket is closed."),
    "payment_unavailable": _("Payment is temporarily unavailable."),
    "payment_in_progress": _("Another payment attempt is still in progress."),
    "checkout_window_unavailable": _(
        "There is not enough time to start online payment for this reservation."
    ),
    "booking_hold_unavailable": _("Reservations are unavailable until checkout is ready."),
    "booking_profile_required": _(
        "Complete your name and verify your phone before reserving a time."
    ),
    "booking_self_unavailable": _("Choose an appointment with another provider."),
    "booking_customer_hold_limit": _(
        "Release your current hold before reserving another appointment."
    ),
    "booking_provider_hold_limit": _(
        "This provider has reached the temporary reservation limit. Try again shortly."
    ),
    "booking_deposit_policy_unavailable": _(
        "Reservations for this total are unavailable under the current deposit policy."
    ),
    "booking_time_unavailable": _("This appointment time is unavailable. Choose another time."),
    "booking_hold_elapsed": _("This temporary reservation has ended."),
    "booking_change_elapsed": _("The response deadline for this request has passed."),
    "booking_change_closed": _("The appointment change window has closed."),
    "booking_change_pending": _("Resolve the pending request before submitting another one."),
    "booking_change_request_limit": _("The daily limit for change requests has been reached."),
    "booking_invalid_state": _("The current appointment state does not allow this action."),
    "booking_check_unavailable": _("Appointments are temporarily unavailable. Try again shortly."),
    "booking_verification_unavailable": _("Deposit verification is unavailable."),
    "booking_receipt_conflict": _(
        "This deposit reference could not be matched to the appointment."
    ),
    "validation_error": _("Check the submitted fields."),
    "authentication_required": _("Sign in to continue."),
    "forbidden": _("This operation is unavailable in the current session."),
    "csrf_failed": _("The request could not be verified."),
    "email_verification_unavailable": _("This email is unavailable for ownership verification."),
    "invalid_credentials": _("The credentials are invalid."),
    "invalid_otp": _("The code is invalid or expired."),
    "invalid_flow": _("Start a new verification flow."),
    "invalid_challenge": _("Start a new verification challenge."),
    "invalid_proof": _("Reauthenticate to continue."),
    "password_reuse": _("Choose a password different from your current password."),
    "weak_password": _("Choose a stronger password."),
    "identity_conflict": _("This contact could not be assigned."),
    "password_state_conflict": _("This password operation is unavailable."),
    "session_changed": _("The session changed. Refresh and try again."),
    "rate_limited": _("Too many requests. Try again later."),
    "security_unavailable": _("Authentication is temporarily unavailable."),
    "request_too_large": _("The request body is too large."),
    "unsupported_media_type": _("Send an application/json body."),
    "parse_error": _("Send a valid JSON object."),
    "reauthentication_unavailable": _("This reauthentication method is unavailable."),
    "method_not_allowed": _("This method is unavailable."),
    "bad_request": _("Check the request and try again."),
    "server_error": _("Something went wrong. Please try again."),
    "not_found": _("The requested item or page was not found."),
    "not_acceptable": _("The requested response format is unavailable."),
    "throttled": _("Too many requests. Try again later."),
    "not_authenticated": _("Sign in to continue."),
    "permission_denied": _("This operation is unavailable in the current session."),
    "authentication_failed": _("Sign in again to continue."),
    "registration_incomplete": _("Complete all required business details before continuing."),
    "stale_revision": _("This workspace has changed. Refresh and try again."),
    "provider_disable_required": _(
        "Ask the owner to disable provider eligibility before removing this member."
    ),
    "verified_phone_required": _("Verify your phone number to see and respond to invitations."),
    "invalid_location": _("Select an Iranian city and its province."),
    "owner_identity_unavailable": _("Owner details submission is temporarily unavailable."),
    "owner_identity_review_required": _(
        "Approve the current owner details before publishing this business."
    ),
    "administrative_area_required": _(
        "Enter a province, district, or equivalent administrative area."
    ),
    "provider_has_active_bookings": _(
        "Cannot disable this service provider while unresolved bookings exist. Cancel the outstanding bookings or wait until they are completed."
    ),
    "provider_booking_check_unavailable": _(
        "Provider bookings could not be checked. Try again later."
    ),
    "catalog_unavailable": _("Catalog data is unavailable."),
    "location_unavailable": _("Locations are unavailable."),
    "tenant_unavailable": _("Business workspaces are temporarily unavailable."),
    "category_unavailable": _("Select an available business category."),
    "invalid_price_unit": _("Supply a whole-toman price and the TOMAN unit together."),
    "invalid_toman_price": _("Enter a whole-toman amount from zero to 999,999,999."),
    "invalid_medical_classification": _("Choose specialties that match the medical business type."),
    "medical_classification_conflict": _(
        "Resolve incompatible staff specialties or active offerings before changing the classification."
    ),
    "medical_specialty_required": _(
        "Assign a compatible medical specialty before enabling this provider or offering."
    ),
    "medical_publication_disabled": _("Medical publication is disabled in this environment."),
    "delivery_outcome_unknown": _(
        "SMS delivery could not be confirmed. Check its status before resending."
    ),
    "final_owner_protected": _("The business must retain its owner."),
    "idempotency_conflict": _("This request key was already used for different values."),
    "idempotency_result_unavailable": _("The original operation result is no longer available."),
    "image_limit_reached": _("This business already has the maximum number of images."),
    "invalid_image": _("Choose a valid JPEG, PNG, or WebP image that meets the upload limits."),
    "invalid_image_order": _("Send every image once in the desired order."),
    "invalid_transition": _("The current status does not allow this change."),
    "invitation_conflict": _(
        "Revoke the pending invitation before inviting this phone to a different role."
    ),
    "invitation_unavailable": _("This invitation is no longer available."),
    "media_unavailable": _("Business images are temporarily unavailable."),
    "membership_role_conflict": _("An existing membership prevents this change."),
    "offering_terms_changed": _("The selected services changed. Refresh and choose again."),
    "schedule_interval_conflict": _("This interval overlaps another interval on the schedule."),
    "schedule_has_active_bookings": _(
        "Resolve the affected appointments before changing the schedule."
    ),
    "schedule_booking_check_unavailable": _("Appointment protection is temporarily unavailable."),
    "schedule_read_unavailable": _("The schedule is changing. Try again shortly."),
    "schedule_block_elapsed": _("This block has already ended."),
    "offering_exists": _("You already have an offering for this template."),
    "operation_expired": _("This operation has expired. Start again."),
    "operation_in_progress": _("This operation is still in progress. Try again shortly."),
    "profession_unavailable": _("Select an available profession."),
    "booking_admission_unavailable": _("New booking is currently unavailable for this business."),
    "wallet_funding_unavailable": _("Verified funding is unavailable."),
    "wallet_funds_unavailable": _("There are insufficient eligible funds for this operation."),
    "wallet_invalid_source": _("This financial operation does not match the recorded source."),
    "wallet_invalid_state": _("This financial operation is unavailable in the current state."),
    "wallet_not_due": _("The financial operation is not due yet."),
    "wallet_temporarily_unavailable": _(
        "The wallet is temporarily unavailable. Try again shortly."
    ),
    "payout_unavailable": _("Payout account management is currently unavailable."),
    "payout_identity_required": _("Approved owner details are required."),
    "payout_sheba_invalid": _("Enter a valid Iranian Sheba number."),
    "payout_evidence_mismatch": _("The submitted account does not match the independent evidence."),
    "revision_required": _("Refresh the current version before submitting changes."),
    "template_unavailable": _("This template can no longer be selected."),
    "draft_rate_limited": _("Too many requests. Try again later."),
    "image_rate_limited": _("Too many requests. Try again later."),
    "invitation_rate_limited": _("Too many requests. Try again later."),
}

FIELD_MESSAGES = {
    "description.min_length": _(
        "Enter at least 10 meaningful characters and no more than 3,000 characters."
    ),
    "description.max_length": _(
        "Enter at least 10 meaningful characters and no more than 3,000 characters."
    ),
    "description.invalid": _("Remove unsupported characters from the description."),
    "booking_query_range": _("Choose an appointment date range of up to 90 days."),
    "invalid_schedule_time": _("Enter a time in HH:mm format."),
    "invalid_schedule_interval": _("The end must be after the start."),
    "invalid_booking_window": _("Choose valid booking window settings."),
    "schedule_date_out_of_range": _("Choose a date within the allowed range."),
    "schedule_query_range": _("Choose a shorter date range."),
    "schedule_interval_limit": _("There are too many intervals for this day."),
    "overlapping_schedule_intervals": _("Intervals of the same kind cannot overlap."),
    "break_outside_work": _("Each recurring break must fit inside working hours."),
    "schedule_block_limit": _("Remove a future time block before adding another."),
    "schedule_block_too_long": _("A time block can last at most 90 days."),
    "bundle_too_long": _("The selected services take too long for one appointment."),
    "invalid_national_id": _("Enter a valid national ID."),
    "invalid_postal_code": _("Enter a ten-digit postal code."),
    "invalid_legal_entity_id": _(
        "Enter an eleven-digit legal entity identifier for a legal entity only."
    ),
    "invalid_building_number": _(
        "Enter the building number or select that the address has no building number."
    ),
    "invalid_location": _("Select an Iranian city and its province."),
    "invalid_timezone": _("Select a valid timezone."),
    "invalid_name": _("Enter a single-line name without control characters."),
    "invalid_description": _(
        "Enter a description without control characters other than line breaks."
    ),
    "required": _("This field is required."),
    "blank": _("This field cannot be blank."),
    "null": _("This field cannot be null."),
    "invalid": _("Check this field."),
    "invalid_choice": _("Select an available option."),
    "invalid_email": _("Enter a valid email address."),
    "invalid_phone": _("Enter a valid Iranian mobile number."),
    "invalid_price_unit": _("Supply a whole-toman price and the TOMAN unit together."),
    "invalid_code": _("Enter a six-digit verification code."),
    "password_mismatch": _("The passwords do not match."),
    "unknown_field": _("Remove the unsupported field or parameter."),
    "duplicate_parameter": _("Supply this parameter once."),
    "duplicate": _("Supply each value only once."),
    "max_length": _("This value is too long."),
    "min_length": _("This value is too short."),
    "max_value": _("Enter a value within the allowed maximum."),
    "min_value": _("Enter a value at or above the allowed minimum."),
    "max_string_length": _("The number is too long."),
    "max_digits": _("This number has too many digits."),
    "max_decimal_places": _("This number has too many decimal places."),
    "max_whole_digits": _("The whole number has too many digits."),
    "not_a_list": _("Enter a list of values."),
    "not_a_dict": _("Enter an object with named fields."),
    "empty": _("Add at least one value."),
    "empty_patch": _("Supply at least one field."),
    "no_name": _("Supply a file with a filename."),
    "blank_name": _("Enter a nonblank name."),
    "invalid_text": _("Remove unsupported characters."),
    "region_country_mismatch": _("Select a region in this country."),
    "code.invalid": _("Enter a six-digit verification code."),
    "phone_number.invalid": _("Enter a valid phone number."),
    "phone.invalid": _("Enter a valid Iranian mobile number."),
    "contact_phone.invalid": _("Enter a valid Iranian mobile or landline number."),
    "email.invalid": _("Enter a valid email address."),
    "idempotency_key.invalid": _("Supply an idempotency UUID."),
    "revision.invalid": _("Supply a quoted revision number."),
    "price_tomans.invalid": _("Enter a whole-toman amount from zero to 999,999,999."),
    "price_unit.invalid_choice": _("Use TOMAN as the price unit."),
    "duration_minutes.min_value": _("Enter a duration of at least one minute."),
    "duration_minutes.max_value": _("Enter a duration of at most %(limit)s minutes."),
    "buffer_before_minutes.max_value": _("Enter at most %(limit)s minutes of preparation time."),
    "buffer_after_minutes.max_value": _("Enter at most %(limit)s minutes of recovery time."),
    "lang.invalid_choice": _("Select a supported language."),
    "locale.invalid_choice": _("Select a supported language."),
    "items.duplicate": _("A phone can appear once per batch."),
}

VARIANTS = {
    "tenant_access": _("Access unavailable."),
    "location_not_found": _("The location or page was not found."),
    "multipart_length": _("A multipart body needs a content length."),
    "upload_too_large": _("The upload is too large."),
    "template_name_blank": _("Supply a name or null to inherit."),
    "custom_name_required": _("Supply a custom service name."),
}


FIELD_LIMITS = {
    "duration_minutes.max_value": 720,
    "buffer_before_minutes.max_value": 180,
    "buffer_after_minutes.max_value": 180,
}


def api_message(code):
    return str(MESSAGES.get(code, _("The request failed.")))


def field_message(field, code):
    key = f"{field}.{code}"
    text = str(FIELD_MESSAGES.get(key, FIELD_MESSAGES.get(code, FIELD_MESSAGES["invalid"])))
    limit = FIELD_LIMITS.get(key)
    return text if limit is None else text % {"limit": limit}


def error_body(code, *, variant=None, **extra):
    message = str(VARIANTS[variant]) if variant else api_message(code)
    return {"error": {"code": code, "message": message, **extra}}
