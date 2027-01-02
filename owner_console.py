"""Owner-only Telegram console for payment and VIP delivery reconciliation.

This module is registered by owner_console_runtime only when explicit TEST-mode
and dedicated TEST-database guards pass. It must never be activated in production.
"""
from __future__ import annotations

from typing import Any
from datetime import datetime, timezone

import admin_panel
import vip_membership
import report_scheduler
import trade_outbox

RETRY_CONFIRMATION_TEXT = "أؤكد أنني فحصت القناة وتأكدت أن الرسالة غير موجودة"
RETRY_CONFIRMATION_TTL_SECONDS = 300
PENDING_INPUT_TTL_SECONDS = 300


def _retry_confirmation_matches(value: Any) -> bool:
    return isinstance(value,str) and value.strip()==RETRY_CONFIRMATION_TEXT


def _pending_input_is_fresh(context: Any, key: str, *, now: Any=None) -> bool:
    requested_at=getattr(context,"user_data",{}).get(f"{key}_requested_at")
    try:
        requested=datetime.fromisoformat(requested_at)
        if requested.tzinfo is None:
            return False
        instant=now or datetime.now(timezone.utc)
        if instant.tzinfo is None:
            return False
        age=(instant.astimezone(timezone.utc)-requested.astimezone(timezone.utc)).total_seconds()
        return 0 <= age <= PENDING_INPUT_TTL_SECONDS
    except (TypeError,ValueError):
        return False


def _is_owner(update: Any, owner_telegram_id: int) -> bool:
    user=getattr(update,"effective_user",None)
    chat=getattr(update,"effective_chat",None)
    # Never expose payment/customer information in groups or channels.
    return bool(user and chat and getattr(chat,"type",None)=="private"
                and type(getattr(user,"id",None)) is int
                and user.id==owner_telegram_id)


def _dashboard_text(owner_id: int) -> str:
    data=admin_panel.dashboard_summary(owner_id)
    return (
        "لوحة GOLD AI ELITE — المالك فقط\n\n"
        f"إجمالي المستخدمين: {data['users_total']}\n"
        f"المحظورون: {data['users_blocked']}\n"
        f"طلبات الدفع المفتوحة: {data['pending_payments']}\n"
        f"المدفوعات المؤكدة: {data['confirmed_payments']}\n"
        f"اشتراكات VIP النشطة: {data['active_subscriptions']}\n"
        f"اشتراكات مجدولة: {data['scheduled_subscriptions']}\n"
        f"اشتراكات منتهية: {data['expired_subscriptions']}\n"
        f"اشتراكات ملغاة: {data['cancelled_subscriptions']}"
    )


def _console_view(owner_id: int):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    text=_dashboard_text(owner_id)
    keyboard=[
        [InlineKeyboardButton("💳 المدفوعات",callback_data="pay:list:0"),InlineKeyboardButton("👥 المشتركون",callback_data="users:list:0")],
        [InlineKeyboardButton("📅 الاشتراكات",callback_data="subs:list:0"),InlineKeyboardButton("📊 الإحصائيات",callback_data="stats:show:0")],
        [InlineKeyboardButton("🔄 تحديث",callback_data="owner:refresh")]
    ]
    payments=admin_panel.list_payment_requests(
        owner_id,status="verified_waiting_owner",limit=5)
    if payments:
        text+="\n\nطلبات بانتظار تأكيد المالك:"
        for item in payments:
            txid=(item.get("txid") or "")
            text+=(f"\n\nطلب #{item['id']} — حساب {item['telegram_id']}"
                   f"\nالباقة: {item['package_code']} | المبلغ: {item['expected_amount_usdt']} USDT"
                   f"\nTXID: {txid[:12]}…")
            keyboard.append([
                InlineKeyboardButton(f"تأكيد #{item['id']}",callback_data=f"pay:confirm:{item['id']}"),
                InlineKeyboardButton(f"رفض #{item['id']}",callback_data=f"pay:reject:{item['id']}")
            ])
    else:
        text+="\n\nلا توجد دفعات موثقة بانتظار قرار المالك."

    needs_review=admin_panel.list_payment_requests(
        owner_id,status="needs_review",limit=5)
    if needs_review:
        text+="\n\nمدفوعات بانتظار فحص TRON (لا يمكن تأكيدها من هنا):"
        for item in needs_review:
            txid=(item.get("txid") or "")
            text+=(f"\nطلب #{item['id']} — حساب {item['telegram_id']}"
                   f" | {item['expected_amount_usdt']} USDT"
                   f"\nTXID: {txid[:12]}…")

    uncertain=vip_membership.list_uncertain_invite_actions(owner_id,limit=5)
    if uncertain:
        text+="\n\nدعوات VIP غير المؤكدة: افحص محادثة العميل الخاصة أولاً؛ لا تسمح بإعادة الإرسال إلا بعد التأكد أن الرسالة لم تصل."
        for item in uncertain:
            text+=(f"\n\nإجراء #{item['id']} — حساب {item['telegram_id']}"
                   f"\nحالة الاشتراك: {item['subscription_status'] or 'غير موجود'}"
                   "\nالسبب: راجع السجل التشغيلي الداخلي؛ تفاصيل الخطأ مخفية.")
            try:
                expiry=datetime.fromisoformat(
                    item["invite_expires_at_utc"].replace("Z","+00:00"))
                now_utc=datetime.now(timezone.utc)
                starts=datetime.fromisoformat(item["starts_at_utc"].replace("Z","+00:00"))
                ends=datetime.fromisoformat(item["ends_at_utc"].replace("Z","+00:00"))
                link_valid=bool(item["invite_link"] and expiry.tzinfo is not None
                    and starts.tzinfo is not None and ends.tzinfo is not None
                    and starts.astimezone(timezone.utc)<=now_utc
                    and ends.astimezone(timezone.utc)>now_utc
                    and expiry.astimezone(timezone.utc)>now_utc)
            except (AttributeError,ValueError):
                link_valid=False
            if link_valid and item["subscription_status"]=="active":
                keyboard.append([
                    InlineKeyboardButton(f"تأكيد وصول الرسالة #{item['id']}",callback_data=f"vip:delivered:{item['id']}"),
                    InlineKeyboardButton(f"السماح بإعادة الإرسال #{item['id']}",callback_data=f"vip:retry:{item['id']}")
                ])
            else:
                text+="\nيلزم فحص يدوي للرابط/الاشتراك؛ لا يتوفر إجراء آلي آمن."
    else:
        text+="\n\nلا توجد رسائل دعوة VIP معلّقة للمراجعة."
    uncertain_reports=report_scheduler.list_uncertain_deliveries(owner_id,limit=5)
    if uncertain_reports:
        text+="\n\nتقارير Telegram غير المؤكدة: افحص القناة المستهدفة؛ أدخل رقم الرسالة الفعلي إذا كانت موجودة، ولا تسمح بالإعادة إلا إذا تأكدت من عدم وجودها."
        for item in uncertain_reports:
            text+=(f"\n\nتسليم #{item['id']} — {item['channel_type']}"
                   f" | {item['period_type']} | التقرير #{item['report_id']}"
                   "\nالسبب: راجع السجل التشغيلي الداخلي؛ تفاصيل الخطأ مخفية.")
            keyboard.append([
                InlineKeyboardButton(f"تأكيد إرسال التقرير #{item['id']}",callback_data=f"report:sent:{item['id']}"),
                InlineKeyboardButton(f"السماح بإعادة التقرير #{item['id']}",callback_data=f"report:retry:{item['id']}")
            ])
    else:
        text+="\n\nلا توجد تقارير معلّقة للمطابقة."

    uncertain_trades=trade_outbox.list_uncertain_notifications(owner_id,limit=5)
    if uncertain_trades:
        text+="\n\nإشعارات الصفقات غير المؤكدة: افحص القناة المستهدفة أولاً؛ لا تؤكد الإرسال إلا برقم الرسالة الفعلي، ولا تسمح بالإعادة إلا بعد التأكد من عدم وجود الرسالة."
        for item in uncertain_trades:
            preview=(item.get("message_text") or "").replace("\n"," ")[:140]
            text+=(f"\n\nإشعار #{item['id']} — الصفقة #{item['trade_id'] or 'غير مرتبطة'}"
                   f"\nالقناة: {item['channel_type']} | النوع: {item['notification_type']}"
                   f"\nالمحاولات: {item['attempts']} | النص: {preview}"
                   "\nالسبب: راجع السجل التشغيلي الداخلي؛ تفاصيل الخطأ مخفية.")
            keyboard.append([
                InlineKeyboardButton(f"تأكيد وصول الإشعار #{item['id']}",callback_data=f"trade:sent:{item['id']}"),
                InlineKeyboardButton(f"السماح بإعادة الإرسال #{item['id']}",callback_data=f"trade:retry:{item['id']}")
            ])
    else:
        text+="\n\nلا توجد إشعارات صفقات معلّقة للمطابقة."

    return text,InlineKeyboardMarkup(keyboard)


def register_owner_console(application: Any, owner_telegram_id: int) -> None:
    """Register isolated owner handlers on an existing PTB Application.

    Runtime registration is permitted only after TEST-mode and dedicated
    TEST-database validation; production activation is prohibited.
    """
    if type(owner_telegram_id) is not int or owner_telegram_id<=0:
        raise ValueError("A positive owner Telegram ID is required")
    from telegram import Update
    from telegram.ext import CommandHandler,CallbackQueryHandler,MessageHandler,ContextTypes,filters

    async def show_console(update: Update,context: ContextTypes.DEFAULT_TYPE):
        if not _is_owner(update,owner_telegram_id):
            return
        text,markup=_console_view(owner_telegram_id)
        await update.effective_message.reply_text(text,reply_markup=markup)

    async def callbacks(update: Update,context: ContextTypes.DEFAULT_TYPE):
        query=update.callback_query
        if not _is_owner(update,owner_telegram_id):
            await query.answer("غير مصرح",show_alert=True)
            return
        await query.answer()
        data=query.data or ""
        import logging
        logging.info("Owner console callback received: %s", data)
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        try:
            for pending_key in (
                "owner_console_trade_sent_id","owner_console_report_sent_id",
                "owner_console_reject_payment_id","owner_console_trade_retry_id",
                "owner_console_report_retry_id","owner_console_vip_retry_id",
                "owner_console_retry_requested_at",
                "owner_console_trade_sent_requested_at",
                "owner_console_report_sent_requested_at",
                "owner_console_reject_payment_requested_at",
                "owner_console_extend_sub_id","owner_console_extend_sub_requested_at",
                "owner_console_cancel_sub_id","owner_console_cancel_sub_requested_at",
            ):
                context.user_data.pop(pending_key,None)
            if data=="owner:refresh":
                text,markup=_console_view(owner_telegram_id)
                await query.edit_message_text(text,reply_markup=markup)
                return
            if data=="users:list:0":
                users=admin_panel.list_users(owner_telegram_id,limit=20)
                lines=["قائمة المشتركين والعملاء — آخر 20 حساباً"]
                for user in users:
                    label=("@" + user["username"]) if user.get("username") else "بدون اسم مستخدم"
                    status="محظور" if user["is_blocked"] else "متاح"
                    lines.append(f"\n{user['telegram_id']} | {label} | {status}")
                keyboard=[]
                for user in users:
                    action="إلغاء الحظر" if user["is_blocked"] else "حظر"
                    keyboard.append([InlineKeyboardButton(f"{action} {user['telegram_id']}",callback_data=f"user:toggle:{user['telegram_id']}")])
                if not users:
                    lines.append("\nلا توجد حسابات مسجلة.")
                keyboard.append([InlineKeyboardButton("رجوع",callback_data="owner:refresh")])
                await query.edit_message_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(keyboard))
                return
            if data=="stats:show:0":
                summary=admin_panel.dashboard_summary(owner_telegram_id)
                lines=[
                    "إحصائيات GOLD AI ELITE",
                    f"إجمالي المستخدمين: {summary['users_total']}",
                    f"المحظورون: {summary['users_blocked']}",
                    f"طلبات الدفع المفتوحة: {summary['pending_payments']}",
                    f"المدفوعات المؤكدة: {summary['confirmed_payments']}",
                    f"اشتراكات VIP النشطة: {summary['active_subscriptions']}",
                    f"اشتراكات مجدولة: {summary['scheduled_subscriptions']}",
                    f"اشتراكات منتهية: {summary['expired_subscriptions']}",
                    f"اشتراكات ملغاة: {summary['cancelled_subscriptions']}",
                ]
                await query.edit_message_text("\n".join(lines),reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("رجوع",callback_data="owner:refresh")]]))
                return
            if data=="pay:list:0":
                requests=admin_panel.list_payment_requests(owner_telegram_id,limit=20)
                lines=["طلبات الدفع — آخر 20 طلباً"]
                keyboard=[]
                for item in requests:
                    lines.append(f"\nطلب #{item['id']} | حساب {item['telegram_id']} | {item['package_code']} | {item['expected_amount_usdt']} USDT | الحالة: {item['status']}")
                    if item["status"]=="verified_waiting_owner":
                        keyboard.append([InlineKeyboardButton(f"تأكيد #{item['id']}",callback_data=f"pay:confirm:{item['id']}"),InlineKeyboardButton(f"رفض #{item['id']}",callback_data=f"pay:reject:{item['id']}")])
                if not requests:
                    lines.append("\nلا توجد طلبات دفع.")
                keyboard.append([InlineKeyboardButton("رجوع",callback_data="owner:refresh")])
                await query.edit_message_text("\n".join(lines),reply_markup=InlineKeyboardMarkup(keyboard))
                return
            if data=="subs:list:0":
                keyboard=[
                    [InlineKeyboardButton("النشطة",callback_data="subs:status:active"),InlineKeyboardButton("المجدولة",callback_data="subs:status:scheduled")],
                    [InlineKeyboardButton("المنتهية",callback_data="subs:status:expired"),InlineKeyboardButton("الملغاة",callback_data="subs:status:cancelled")],
                    [InlineKeyboardButton("رجوع",callback_data="owner:refresh")]
                ]
                await query.edit_message_text("إدارة الاشتراكات — اختر الحالة:",reply_markup=InlineKeyboardMarkup(keyboard))
                return
            if data.startswith("subs:status:"):
                selected=data.rsplit(":",1)[1]
                if selected not in {"active","scheduled","expired","cancelled"}:
                    raise ValueError("Invalid subscription status")
                all_subs=admin_panel.list_subscriptions(owner_telegram_id,limit=100)
                now=datetime.now(timezone.utc)
                def parsed(value):
                    return datetime.fromisoformat(value.replace("Z","+00:00")).astimezone(timezone.utc)
                if selected=="scheduled":
                    subs=[item for item in all_subs if item["status"]=="active" and parsed(item["starts_at_utc"])>now]
                elif selected=="active":
                    subs=[item for item in all_subs if item["status"]=="active" and parsed(item["starts_at_utc"])<=now and parsed(item["ends_at_utc"])>now]
                else:
                    subs=[item for item in all_subs if item["status"]==selected]
                lines=[f"الاشتراكات — {selected} — آخر 15"]
                keyboard=[]
                for sub in subs[:15]:
                    lines.append(f"\nاشتراك #{sub['id']} | حساب {sub['telegram_id']} | {sub['package_code']} | ينتهي {sub['ends_at_utc']}")
                    if selected in {"active","expired"}:
                        keyboard.append([InlineKeyboardButton(f"تمديد #{sub['id']}",callback_data=f"sub:extend:{sub['id']}"),InlineKeyboardButton(f"إلغاء #{sub['id']}",callback_data=f"sub:cancel:{sub['id']}")])
                if not subs:
                    lines.append("\nلا توجد اشتراكات في هذه الحالة.")
                keyboard.append([InlineKeyboardButton("رجوع للاشتراكات",callback_data="subs:list:0"),InlineKeyboardButton("الرئيسية",callback_data="owner:refresh")])
                await query.edit_message_text("\n".join(lines),reply_markup=InlineKeyboardMarkup(keyboard))
                return
                lines=["الاشتراكات النشطة والمجدولة — آخر 15 اشتراكاً"]
                keyboard=[]
                for sub in subs:
                    lines.append(f"\nاشتراك #{sub['id']} | حساب {sub['telegram_id']} | {sub['package_code']} | ينتهي {sub['ends_at_utc']}")
                    keyboard.append([InlineKeyboardButton(f"تمديد #{sub['id']}",callback_data=f"sub:extend:{sub['id']}"), InlineKeyboardButton(f"إلغاء #{sub['id']}",callback_data=f"sub:cancel:{sub['id']}")])
                if not subs:
                    lines.append("\nلا توجد اشتراكات نشطة أو مجدولة.")
                keyboard.append([InlineKeyboardButton("رجوع",callback_data="owner:refresh")])
                await query.edit_message_text("\n".join(lines),reply_markup=InlineKeyboardMarkup(keyboard))
                return
            parts=data.split(":")
            if len(parts)==3 and parts[0]=="user" and parts[1]=="toggle":
                target_user=int(parts[2])
                record=next((u for u in admin_panel.list_users(owner_telegram_id,limit=500) if int(u["telegram_id"])==target_user),None)
                if record is None:
                    raise ValueError("User not found")
                new_blocked=not bool(record["is_blocked"])
                admin_panel.set_user_blocked(owner_telegram_id,target_user,new_blocked)
                status_text="تم حظر الحساب" if new_blocked else "تم رفع الحظر عن الحساب"
                await query.edit_message_text(f"{status_text} {target_user}.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("رجوع للمشتركين",callback_data="users:list:0")],[InlineKeyboardButton("الرئيسية",callback_data="owner:refresh")]]))
                return
            if len(parts)!=3:
                raise ValueError("طلب غير صالح")
            kind,decision,raw_id=parts
            target_id=int(raw_id)
            if kind=="pay" and decision=="confirm":
                result=admin_panel.confirm_payment(owner_telegram_id,target_id)
                await query.edit_message_text(
                    f"تم تأكيد الدفع #{target_id} وإنشاء الاشتراك #{result['subscription_id']}.\n"
                    "سيعالج عامل VIP الدعوة وفق دورة التشغيل المعتمدة.")
                return
            if kind=="pay" and decision=="reject":
                context.user_data.pop("owner_console_trade_sent_id",None)
                context.user_data.pop("owner_console_report_sent_id",None)
                context.user_data["owner_console_reject_payment_id"]=target_id
                context.user_data["owner_console_reject_payment_requested_at"]=datetime.now(timezone.utc).isoformat()
                await query.edit_message_text(
                    f"اكتب سبب رفض طلب الدفع #{target_id} في رسالة واحدة.")
                return
            if kind=="trade" and decision=="sent":
                context.user_data.pop("owner_console_report_sent_id",None)
                context.user_data.pop("owner_console_reject_payment_id",None)
                context.user_data["owner_console_trade_sent_id"]=target_id
                context.user_data["owner_console_trade_sent_requested_at"]=datetime.now(timezone.utc).isoformat()
                await query.edit_message_text(
                    f"أدخل رقم رسالة Telegram للإشعار #{target_id} بعد التأكد من وجوده في القناة المستهدفة.")
                return
            if kind=="trade" and decision=="retry":
                context.user_data["owner_console_trade_retry_id"]=target_id
                context.user_data["owner_console_retry_requested_at"]=datetime.now(timezone.utc).isoformat()
                await query.edit_message_text(
                    f"قبل إعادة محاولة الإشعار #{target_id}، افحص القناة المستهدفة ثم اكتب العبارة حرفياً:\n{RETRY_CONFIRMATION_TEXT}")
                return
            if kind=="report" and decision=="sent":
                context.user_data.pop("owner_console_trade_sent_id",None)
                context.user_data.pop("owner_console_reject_payment_id",None)
                context.user_data["owner_console_report_sent_id"]=target_id
                context.user_data["owner_console_report_sent_requested_at"]=datetime.now(timezone.utc).isoformat()
                await query.edit_message_text(
                    f"أدخل رقم رسالة Telegram للتقرير #{target_id} بعد التأكد من وجودها في القناة.")
                return
            if kind=="report" and decision=="retry":
                context.user_data["owner_console_report_retry_id"]=target_id
                context.user_data["owner_console_retry_requested_at"]=datetime.now(timezone.utc).isoformat()
                await query.edit_message_text(
                    f"قبل إعادة محاولة التقرير #{target_id}، افحص القناة المستهدفة ثم اكتب العبارة حرفياً:\n{RETRY_CONFIRMATION_TEXT}")
                return
            if kind=="vip" and decision=="delivered":
                result=vip_membership.reconcile_uncertain_invite(
                    owner_telegram_id,target_id,decision,
                    "Owner verified the private Telegram message was delivered")
                await query.edit_message_text(
                    f"تم تسجيل وصول الرسالة بعد تحققك.\nحالة الإجراء: {result['status']}")
                return
            if kind=="sub" and decision=="extend":
                context.user_data["owner_console_extend_sub_id"]=target_id
                context.user_data["owner_console_extend_sub_requested_at"]=datetime.now(timezone.utc).isoformat()
                await query.edit_message_text(
                    f"لتمديد الاشتراك #{target_id}، أرسل عدد الأيام ثم الرمز | ثم سبب التمديد. مثال: 10 | تعويض توقف الخدمة")
                return
            if kind=="sub" and decision=="cancel":
                context.user_data["owner_console_cancel_sub_id"]=target_id
                context.user_data["owner_console_cancel_sub_requested_at"]=datetime.now(timezone.utc).isoformat()
                await query.edit_message_text(
                    f"اكتب سبب إلغاء الاشتراك #{target_id}. لن يتم الإلغاء إلا بعد إرسال السبب.")
                return
            if kind=="vip" and decision=="retry":
                context.user_data["owner_console_vip_retry_id"]=target_id
                context.user_data["owner_console_retry_requested_at"]=datetime.now(timezone.utc).isoformat()
                await query.edit_message_text(
                    f"قبل إعادة إرسال دعوة VIP #{target_id}، افحص محادثة العميل الخاصة ثم اكتب العبارة حرفياً:\n{RETRY_CONFIRMATION_TEXT}")
                return
            raise ValueError("إجراء غير معروف")
        except Exception as exc:
            import logging
            logging.exception("Owner console callback failed; callback_data=%s", data)
            await query.edit_message_text("تعذر تنفيذ العملية. راجع السجل التشغيلي الداخلي.")

    async def rejection_reason(update: Update,context: ContextTypes.DEFAULT_TYPE):
        if not _is_owner(update,owner_telegram_id):
            return
        raw=(update.effective_message.text or "").strip()
        retry_keys=(
            ("owner_console_trade_retry_id","trade"),
            ("owner_console_report_retry_id","report"),
            ("owner_console_vip_retry_id","vip"),
        )
        pending_retry=next(((key,kind) for key,kind in retry_keys
                            if context.user_data.get(key) is not None),None)
        if pending_retry is not None:
            key,kind=pending_retry
            requested_at=context.user_data.get("owner_console_retry_requested_at")
            try:
                requested=datetime.fromisoformat(requested_at)
                age=(datetime.now(timezone.utc)-requested.astimezone(timezone.utc)).total_seconds()
                fresh=0 <= age <= RETRY_CONFIRMATION_TTL_SECONDS
            except (TypeError,ValueError):
                fresh=False
            if not fresh:
                context.user_data.pop(key,None)
                context.user_data.pop("owner_console_retry_requested_at",None)
                await update.effective_message.reply_text(
                    "انتهت مهلة التأكيد. افتح لوحة المالك مجدداً واطلب الإجراء بعد فحص القناة.")
                return
            if not _retry_confirmation_matches(raw):
                await update.effective_message.reply_text(
                    "لم تتطابق العبارة. لم تُنفذ إعادة الإرسال. أعد كتابة العبارة المطلوبة حرفياً.")
                return
            target_id=context.user_data.pop(key)
            context.user_data.pop("owner_console_retry_requested_at",None)
            try:
                if kind=="trade":
                    result=trade_outbox.authorize_uncertain_retry(
                        owner_telegram_id,target_id,"I_CONFIRMED_NOT_SENT",
                        "Owner manually inspected the target channel and confirmed the message is absent")
                elif kind=="report":
                    result=report_scheduler.reconcile_uncertain_delivery(
                        owner_telegram_id,target_id,"retry",
                        "Owner manually inspected the target channel and confirmed the report is absent")
                else:
                    result=vip_membership.reconcile_uncertain_invite(
                        owner_telegram_id,target_id,"retry",
                        "Owner manually inspected the private chat and confirmed the invite message is absent")
                await update.effective_message.reply_text(
                    f"تم تسجيل موافقتك اليدوية. الحالة: {result['status']}")
            except Exception:
                await update.effective_message.reply_text(
                    "تعذر تنفيذ إعادة المحاولة. راجع السجل التشغيلي الداخلي.")
            return
        extend_id=context.user_data.get("owner_console_extend_sub_id")
        if extend_id is not None:
            if not _pending_input_is_fresh(context,"owner_console_extend_sub"):
                context.user_data.pop("owner_console_extend_sub_id",None)
                context.user_data.pop("owner_console_extend_sub_requested_at",None)
                await update.effective_message.reply_text("انتهت مهلة التمديد. افتح قائمة الاشتراكات واطلب التمديد مجدداً.")
                return
            try:
                raw_days, separator, reason = raw.partition("|")
                if not separator:
                    raise ValueError("Extension input requires days and a reason.")
                result=admin_panel.extend_subscription(owner_telegram_id,extend_id,raw_days.strip(),reason.strip())
                context.user_data.pop("owner_console_extend_sub_id",None)
                context.user_data.pop("owner_console_extend_sub_requested_at",None)
                await update.effective_message.reply_text(f"تم تمديد الاشتراك #{extend_id} لمدة {result['extra_days']} يوم.")
            except Exception:
                await update.effective_message.reply_text("تعذر تمديد الاشتراك. تأكد من كتابة الأيام | السبب، ثم راجع السجل التشغيلي.")
            return
        cancel_id=context.user_data.get("owner_console_cancel_sub_id")
        if cancel_id is not None:
            if not _pending_input_is_fresh(context,"owner_console_cancel_sub"):
                context.user_data.pop("owner_console_cancel_sub_id",None)
                context.user_data.pop("owner_console_cancel_sub_requested_at",None)
                await update.effective_message.reply_text("انتهت مهلة الإلغاء. افتح قائمة الاشتراكات واطلب الإلغاء مجدداً.")
                return
            try:
                admin_panel.cancel_subscription(owner_telegram_id,cancel_id,raw)
                context.user_data.pop("owner_console_cancel_sub_id",None)
                context.user_data.pop("owner_console_cancel_sub_requested_at",None)
                await update.effective_message.reply_text(f"تم إلغاء الاشتراك #{cancel_id} وجدولة إزالة العضوية وفق دورة التشغيل.")
            except Exception:
                await update.effective_message.reply_text("تعذر إلغاء الاشتراك. تحقق من السبب ثم راجع السجل التشغيلي.")
            return
        trade_id=context.user_data.get("owner_console_trade_sent_id")
        if trade_id is not None:
            if not _pending_input_is_fresh(context,"owner_console_trade_sent"):
                context.user_data.pop("owner_console_trade_sent_id",None)
                context.user_data.pop("owner_console_trade_sent_requested_at",None)
                await update.effective_message.reply_text("انتهت مهلة إدخال رقم الرسالة. افتح لوحة المالك واطلب المطابقة مجدداً.")
                return
            raw=(update.effective_message.text or "").strip()
            try:
                message_id=int(raw)
                trade_outbox.resolve_uncertain_as_sent(
                    owner_telegram_id,trade_id,message_id)
                context.user_data.pop("owner_console_trade_sent_id",None)
                context.user_data.pop("owner_console_trade_sent_requested_at",None)
                await update.effective_message.reply_text(
                    f"تم تسجيل الإشعار #{trade_id} كمرسل برقم الرسالة {message_id}.")
            except Exception as exc:
                await update.effective_message.reply_text(
                    "تعذر المطابقة. تحقق من رقم الرسالة ثم راجع السجل التشغيلي الداخلي.")
            return
        report_id=context.user_data.get("owner_console_report_sent_id")
        if report_id is not None:
            if not _pending_input_is_fresh(context,"owner_console_report_sent"):
                context.user_data.pop("owner_console_report_sent_id",None)
                context.user_data.pop("owner_console_report_sent_requested_at",None)
                await update.effective_message.reply_text("انتهت مهلة إدخال رقم الرسالة. افتح لوحة المالك واطلب المطابقة مجدداً.")
                return
            raw=(update.effective_message.text or "").strip()
            try:
                message_id=int(raw)
                report_scheduler.reconcile_uncertain_delivery(
                    owner_telegram_id,report_id,"delivered",
                    "Owner verified report presence in the target Telegram channel",
                    telegram_message_id=message_id)
                context.user_data.pop("owner_console_report_sent_id",None)
                context.user_data.pop("owner_console_report_sent_requested_at",None)
                await update.effective_message.reply_text(
                    f"تم تسجيل التقرير #{report_id} كمرسل برقم الرسالة {message_id}.")
            except Exception as exc:
                await update.effective_message.reply_text(
                    "تعذر المطابقة. تحقق من رقم الرسالة ثم راجع السجل التشغيلي الداخلي.")
            return
        target_id=context.user_data.get("owner_console_reject_payment_id")
        if target_id is None:
            return
        if not _pending_input_is_fresh(context,"owner_console_reject_payment"):
            context.user_data.pop("owner_console_reject_payment_id",None)
            context.user_data.pop("owner_console_reject_payment_requested_at",None)
            await update.effective_message.reply_text("انتهت مهلة سبب الرفض. افتح لوحة المالك واطلب الرفض مجدداً.")
            return
        reason=(update.effective_message.text or "").strip()
        try:
            admin_panel.reject_payment(owner_telegram_id,target_id,reason)
            context.user_data.pop("owner_console_reject_payment_id",None)
            context.user_data.pop("owner_console_reject_payment_requested_at",None)
            await update.effective_message.reply_text(f"تم رفض طلب الدفع #{target_id} وتحرير الخصم المرتبط به إن وجد.")
        except Exception as exc:
            await update.effective_message.reply_text("تعذر رفض الطلب. تحقق من سبب الرفض ثم راجع السجل التشغيلي الداخلي.")

    application.add_handler(CommandHandler("goldadmin",show_console))
    application.add_handler(CallbackQueryHandler(callbacks,pattern=r"^(owner:|users:|user:|subs:|sub:|pay:|stats:|vip:|report:|trade:)"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,rejection_reason))
