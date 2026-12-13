"""Every fixed WhatsApp message Eagle Eye sends, in one place."""

MESSAGES = {
    "terms": (
        "🦅 *Welcome to Eagle Eye*\n\n"
        "Snap the result sheet (Form EC8A) pasted at your polling unit and send it here. "
        "We read the numbers, check that the photo is genuine, and compare it with what INEC "
        "uploaded to IReV, polling unit by polling unit. Everyone can see the comparison on the "
        "public dashboard.\n\n"
        "• Your phone number is never shown. Uploads appear as \"Citizen upload\".\n"
        "• Location data inside your photo is removed before it is stored.\n"
        "• Only send real sheets. Edited or AI-made images are detected and flagged.\n\n"
        "Tap *I agree* to start."
    ),
    "menu": (
        "🦅 *Eagle Eye* · {election}\n\n"
        "📸 *Send a photo* of the EC8A result sheet at your polling unit.\n"
        "🔎 *Type a polling-unit code* (e.g. 29-30-05-004) to see its result.\n"
        "📍 *Share your location* to find units near you.\n\n"
        "Live dashboard: {dashboard}"
    ),
    "reading": "🔍 Got it. Reading the sheet and checking it… this takes a few seconds.",
    "photo_failed": "I couldn't download that photo. Please send it again.",
    "not_sheet": (
        "That doesn't look like a polling-unit result sheet (Form EC8A). Please send a clear photo "
        "of the whole sheet: all four corners, the header codes and every party row."
    ),
    "unreadable": (
        "I couldn't read that sheet clearly. Please take another photo in good light, straight on, "
        "with the whole form in the frame."
    ),
    "other_state": (
        "This sheet is from another state ({state}). Eagle Eye is watching the {election} only."
    ),
    "confirm_unit": (
        "I read this sheet as:\n\n"
        "State: *{state}*\nLGA: *{lga}*\nWard: *{ward}*\nUnit: *{name}*\nCode {code}\n\n"
        "Is that correct?"
    ),
    "ask_location": (
        "📍 *Are you at the polling unit now?*\n\n"
        "Share your location and this upload is marked *On site*, which gives it more weight. "
        "Only the distance is kept, never your exact location.\n\nNot there any more? Tap *Skip*."
    ),
    "send_location": "Tap *Send location* below and choose *Send your current location*.",
    "site_on": "📍 *On site:* sent from the polling unit's area.",
    "site_off": "📍 Your location is {km} km from this unit, so it is not marked On site. It still counts.",
    "site_unknown": "📍 Thanks. This unit isn't on our map yet, so we couldn't mark it On site. It still counts.",
    "ask_unit": (
        "📍 Which polling unit is this sheet from? I couldn't read the codes on it.\n\n"
        "• Share your *location* (📎 → Location) and I'll list units near you, or\n"
        "• type the code on the sheet, e.g. *29-30-05-004*, or\n"
        "• type the polling unit's name."
    ),
    "pick_unit": "Pick your polling unit:",
    "no_unit_found": (
        "I couldn't find a polling unit matching \"{text}\". Type the code printed at the top "
        "of the sheet (e.g. 29-30-05-004) or share your location."
    ),
    "no_units_near": "I don't have polling units near that location yet. Please type the code printed on the sheet.",
    "unit_not_found": "There is no polling unit {code} in the {election} register.",
    "published": (
        "✅ *Recorded* · ref *{ref}*\n"
        "{unit}\n\n"
        "*What the sheet says*\n{votes}\n"
        "Total valid votes: *{total}*\n\n"
        "{trust}\n\n{comparison}\n\n{unit_now}\n\n"
        "👉 *See your photo next to IReV:*\n{link}"
    ),
    "first_photo": "🥇 You're the *first voter* to send this unit's sheet.",
    "more_photos": "👥 *{n} voters* have now sent this unit's sheet.",
    "unit_now": "📊 This unit now shows: *{label}*{was}\n{why}",
    "unit_was": " (was: {label})",
    "why_match": "Voters' photos agree with IReV.",
    "why_mismatch": "Voters' photos differ from IReV.",
    "why_contested": "Voters' photos disagree with each other. Open the link to compare them.",
    "why_citizen_only": "INEC hasn't published this unit on IReV yet.",
    "trust_trusted": "🛡️ Photo check: *Verified* ({score}/100).",
    "trust_needs_review": "🟡 Photo check: *needs a human check* ({score}/100).\n{reasons}",
    "trust_suspicious": (
        "🔴 Photo check: *suspicious* ({score}/100). It is shown on the dashboard but not counted "
        "until a reviewer confirms it.\n{reasons}"
    ),
    "cmp_match": "🟢 *Matches IReV.* INEC's upload for this unit has exactly the same numbers.",
    "cmp_mismatch": "🔴 *Does NOT match IReV.*\n{rows}\nThis unit is now flagged on the public dashboard.",
    "cmp_no_irev": "⏳ INEC has not published this unit on IReV yet. We'll compare as soon as it appears.",
    "cmp_dispute": (
        "⚖️ Your sheet's numbers differ from an earlier voter's photo for this unit, so the unit shows as "
        "*Disputed*. Both copies are public until more photos back one of them."
    ),
    "cmp_outweighed": (
        "⚖️ Your numbers differ from another voter's photo for this unit. That copy has more support "
        "for now, so it is the one counted. Both copies stay public."
    ),
    "unit_status": (
        "🗳️ *{unit}*\nCode {code}\n\n"
        "Status: *{status}*\n\n*IReV (INEC)*\n{irev}\n\n*Citizens* ({uploads} upload(s))\n{citizen}\n\n{link}"
    ),
    "sub_status": "🧾 *{ref}* · {unit}\nStatus: {status}\nPhoto check: {verdict} ({score}/100)\n{link}",
    "not_found": "I couldn't find {ref}.",
    "no_voice": "🎙️ Eagle Eye works with photos and text only. Please send a photo of the result sheet.",
    "unsupported": "Please send a *photo* of the result sheet, a polling-unit code, or your location.",
    "cancelled": "Okay, I've dropped that sheet.",
    "error": "Sorry, something went wrong on our side. Please try again in a moment.",
    "btn_agree": "I agree",
    "btn_yes_unit": "Yes, that's it",
    "btn_no_unit": "No, different unit",
    "btn_at_unit": "📍 I'm at the unit",
    "btn_skip": "Skip",
    "btn_upload": "📸 Upload result",
    "btn_check": "🔎 Check a unit",
    "btn_dashboard": "📊 Dashboard",
}


def t(key: str, **values) -> str:
    text = MESSAGES.get(key, key)
    try:
        return text.format(**values)
    except (KeyError, IndexError):
        return text
