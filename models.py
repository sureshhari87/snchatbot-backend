from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from database import Base


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    is_verified = Column(Boolean, nullable=False, default=False)
    is_admin = Column(Boolean, nullable=False, default=False)
    firebase_uid = Column(String, unique=True, nullable=True, index=True)
    auth_provider = Column(String, nullable=True)
    deletion_frozen_at = Column(DateTime, nullable=True)


class AccountErasureReceipt(Base):
    __tablename__ = "account_erasure_receipts"

    id = Column(String(32), primary_key=True)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    deleted_counts = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    external_cleanup_pending = Column(Boolean, nullable=False, default=True)


class UserAddress(Base):
    __tablename__ = "user_addresses"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    label = Column(String, nullable=False, default="home")
    full_name = Column(String, nullable=False)
    phone = Column(String, nullable=True)
    line1 = Column(String, nullable=False)
    line2 = Column(String, nullable=True)
    city = Column(String, nullable=False)
    state = Column(String, nullable=False)
    postal_code = Column(String, nullable=False)
    country = Column(String, nullable=False, default="India")
    is_default = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, nullable=False)


class ProductReview(Base):
    __tablename__ = "product_reviews"
    __table_args__ = (
        UniqueConstraint("user_id", "product_id", name="uq_review_user_product"),
        CheckConstraint("rating >= 1 AND rating <= 5", name="ck_review_rating"),
    )
    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    verified_order_id = Column(
        Integer, ForeignKey("order_snapshots.id", name="fk_review_verified_order"), nullable=True
    )
    rating = Column(Integer, nullable=False)
    title = Column(String(120), nullable=False, default="")
    body = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="pending", index=True)
    display_name = Column(String(40), nullable=False, default="Sona customer")
    fit = Column(String(30), nullable=False, default="notApplicable")
    size_feedback = Column(String(30), nullable=False, default="notApplicable")
    seller_response = Column(String(1000), nullable=True)
    moderation_reason = Column(String(1000), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now)
    moderated_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    moderated_at = Column(DateTime, nullable=True)


class ReviewHelpfulVote(Base):
    __tablename__ = "review_helpful_votes"
    review_id = Column(
        Integer, ForeignKey("product_reviews.id", ondelete="CASCADE"), primary_key=True
    )
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)


class CustomerNotification(Base):
    __tablename__ = "customer_notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "deduplication_key", name="uq_notification_recipient_key"),
    )
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # NULL denotes a backend-generated event, never a customer impersonating admin.
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    deduplication_key = Column(String(100), nullable=False)
    title = Column(String(160), nullable=False)
    body = Column(String(2000), nullable=False)
    target = Column(String(50), nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=utc_now)
    read_at = Column(DateTime, nullable=True)


class NotificationSettings(Base):
    __tablename__ = "notification_settings"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True)
    email_enabled = Column(Boolean, nullable=False, default=True)
    sms_enabled = Column(Boolean, nullable=False, default=False)
    push_enabled = Column(Boolean, nullable=False, default=True)
    marketing_enabled = Column(Boolean, nullable=False, default=False)
    order_updates_enabled = Column(Boolean, nullable=False, default=True)
    chat_updates_enabled = Column(Boolean, nullable=False, default=True)
    appointment_reminders_enabled = Column(Boolean, nullable=False, default=True)
    quiet_hours_start = Column(String, nullable=True)
    quiet_hours_end = Column(String, nullable=True)
    push_token = Column(String, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, nullable=False)


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True, nullable=False)
    description = Column(Text, nullable=True)
    sku = Column(String, unique=True, nullable=True, index=True)
    category = Column(String, index=True)
    metal = Column(String, index=True)
    price = Column(Float, nullable=False)
    image = Column(String)
    in_stock = Column(Boolean, default=True)
    stock_quantity = Column(Integer, nullable=False, default=0)
    is_featured = Column(Boolean, nullable=False, default=False)
    product_type = Column(String, nullable=True, index=True)
    audience = Column(String, nullable=True, index=True)
    purity = Column(String, nullable=True, index=True)
    weight = Column(Float, nullable=True)
    tags = Column(JSON, nullable=True)
    occasion = Column(JSON, nullable=True)
    style = Column(JSON, nullable=True)
    source_id = Column(String, unique=True, nullable=True, index=True)
    source_data = Column(JSON, nullable=True)

    @property
    def attributes(self):
        fields = {
            "images",
            "sizes",
            "sizeOptions",
            "sizeType",
            "goldColor",
            "assurance",
            "readyToShip",
            "madeToOrder",
            "handlingDays",
            "manufacturingDays",
            "sizeAdjustmentDays",
            "dispatchNotBefore",
            "subCategory",
        }
        source = self.source_data or {}
        result = {key: value for key, value in source.items() if key in fields}
        if "videoUrls" in source or "videoUrl" in source:
            from product_media import video_urls

            try:
                result["videoUrls"] = video_urls(source.get("videoUrls", source.get("videoUrl")))
            except ValueError:
                result["videoUrls"] = []
        return result


class CommerceCartItem(Base):
    __tablename__ = "commerce_cart_items"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    options = Column(JSON, nullable=False, default=dict)
    updated_at = Column(DateTime, nullable=False, default=utc_now)


class ProductCategory(Base):
    __tablename__ = "product_categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)
    slug = Column(String, unique=True, nullable=False, index=True)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class SeasonalCollection(Base):
    __tablename__ = "seasonal_collections"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)
    slug = Column(String, unique=True, nullable=False, index=True)
    description = Column(Text, nullable=True)
    season = Column(String, nullable=True)
    starts_at = Column(DateTime, nullable=True)
    ends_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class FeaturedItem(Base):
    __tablename__ = "featured_items"

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    title = Column(String, nullable=True)
    subtitle = Column(String, nullable=True)
    display_order = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class KnowledgeBaseItem(Base):
    __tablename__ = "knowledge_base_items"

    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String, nullable=False, index=True)
    slug = Column(String, unique=True, nullable=False, index=True)
    title = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    tags = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, nullable=False)


class AppConfigEntry(Base):
    __tablename__ = "app_config_entries"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String, unique=True, nullable=False, index=True)
    value = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    is_public = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, nullable=False)


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String, unique=True, index=True, nullable=False)
    user_id = Column(String, index=True)
    last_filters = Column(Text, nullable=True)
    preferences = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String, ForeignKey("chat_sessions.session_id"), index=True)
    user_id = Column(String, index=True)
    role = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ChatResponseAnalytics(Base):
    __tablename__ = "chat_response_analytics"

    id = Column(Integer, primary_key=True, index=True)
    response_id = Column(String, unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(String, index=True, nullable=False)
    user_message = Column(Text, nullable=False)
    assistant_reply = Column(Text, nullable=False)
    intent = Column(String, nullable=False, index=True)
    applied_filters = Column(Text, nullable=True)
    product_ids = Column(Text, nullable=True)
    product_names = Column(Text, nullable=True)
    result_count = Column(Integer, nullable=False, default=0)
    unmatched = Column(Boolean, nullable=False, default=False)
    low_conversion = Column(Boolean, nullable=False, default=False)
    lead_captured = Column(Boolean, nullable=False, default=False)
    reviewed_at = Column(DateTime, nullable=True)
    review_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class ResponseFeedback(Base):
    __tablename__ = "response_feedback"

    id = Column(Integer, primary_key=True, index=True)
    response_id = Column(String, nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(String, nullable=True, index=True)
    feedback_type = Column(String, nullable=False, index=True)
    helpful = Column(Boolean, nullable=True)
    rating = Column(Integer, nullable=True)
    context = Column(String, nullable=True)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class ExternalIntegrationEvent(Base):
    __tablename__ = "external_integration_events"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    service = Column(String, nullable=False, index=True)
    action = Column(String, nullable=False, index=True)
    reference = Column(String, nullable=True, index=True)
    request_payload = Column(Text, nullable=True)
    response_payload = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="received", index=True)
    status_code = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class WishlistItem(Base):
    __tablename__ = "wishlist_items"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class SaveForLaterItem(Base):
    __tablename__ = "save_for_later_items"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class BackInStockSubscription(Base):
    __tablename__ = "back_in_stock_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    email = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    size = Column(String, nullable=True)
    variant = Column(String, nullable=True)
    status = Column(String, nullable=False, default="active", index=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, nullable=False)
    notified_at = Column(DateTime, nullable=True)
    cancelled_at = Column(DateTime, nullable=True)


class PhoneAuthIdentity(Base):
    __tablename__ = "phone_auth_identities"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True)
    phone_hash = Column(String, unique=True, nullable=False, index=True)
    phone_masked = Column(String, nullable=False)
    provider = Column(String, nullable=False, default="onhand")
    verified_at = Column(DateTime, nullable=False)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, nullable=False)


class PhoneOtpChallenge(Base):
    __tablename__ = "phone_otp_challenges"

    id = Column(Integer, primary_key=True, index=True)
    phone_hash = Column(String, nullable=False, index=True)
    phone_masked = Column(String, nullable=False)
    otp_hash = Column(String, nullable=False)
    provider = Column(String, nullable=False, default="onhand", index=True)
    purpose = Column(String, nullable=False, default="login", index=True)
    status = Column(String, nullable=False, default="sent", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=5)
    created_ip = Column(String, nullable=True)
    created_user_agent = Column(String, nullable=True)
    verified_ip = Column(String, nullable=True)
    verified_user_agent = Column(String, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    sent_at = Column(DateTime, default=utc_now, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    verified_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=utc_now, nullable=False)


class CallbackRequest(Base):
    __tablename__ = "callback_requests"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    email = Column(String, nullable=True)
    reason = Column(Text, nullable=True)
    preferred_time = Column(String, nullable=True)
    status = Column(String, nullable=False, default="new")
    created_at = Column(DateTime, default=utc_now, nullable=False)


class AppointmentBooking(Base):
    __tablename__ = "appointment_bookings"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    email = Column(String, nullable=True)
    store_location = Column(String, nullable=False)
    appointment_time = Column(DateTime, nullable=False)
    purpose = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="requested")
    created_at = Column(DateTime, default=utc_now, nullable=False)


class CustomOrderRequest(Base):
    __tablename__ = "custom_order_requests"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=True, index=True)
    session_id = Column(String, nullable=True, index=True)
    description = Column(Text, nullable=False)
    budget = Column(Float, nullable=True)
    metal = Column(String, nullable=True)
    category = Column(String, nullable=True)
    status = Column(String, nullable=False, default="requested")
    created_at = Column(DateTime, default=utc_now, nullable=False)


class AiGeneratedConcept(Base):
    __tablename__ = "ai_generated_concepts"

    id = Column(Integer, primary_key=True, index=True)
    concept_id = Column(String, unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    source_prompt = Column(Text, nullable=False)
    design_brief = Column(Text, nullable=False)
    materials = Column(Text, nullable=True)
    craft_notes = Column(Text, nullable=True)
    image_base64 = Column(Text, nullable=True)
    image_mime_type = Column(String, nullable=True)
    answer_source = Column(String, nullable=False, default="template")
    category = Column(String, nullable=True)
    metal = Column(String, nullable=True)
    gemstones = Column(Text, nullable=True)
    budget = Column(Float, nullable=True)
    related_product_ids = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="generated")
    created_at = Column(DateTime, default=utc_now, nullable=False)


class ComplaintTicket(Base):
    __tablename__ = "complaint_tickets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    order_reference = Column(String, nullable=True, index=True)
    category = Column(String, nullable=False, default="general")
    message = Column(Text, nullable=False)
    priority = Column(String, nullable=False, default="normal")
    status = Column(String, nullable=False, default="open")
    created_at = Column(DateTime, default=utc_now, nullable=False)

    deletion_requested_at = Column(DateTime, nullable=True)
    deletion_auth_at = Column(DateTime, nullable=True)
    deletion_confirmed_at = Column(DateTime, nullable=True)


class OrderSupportRequest(Base):
    __tablename__ = "order_support_requests"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    order_reference = Column(String, nullable=True, index=True)
    request_type = Column(String, nullable=False, index=True)
    message = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="received")
    created_at = Column(DateTime, default=utc_now, nullable=False)


class OrderSnapshot(Base):
    __tablename__ = "order_snapshots"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    order_reference = Column(String, nullable=False, index=True)
    status = Column(String, nullable=False, default="placed", index=True)
    total = Column(Float, nullable=False, default=0)
    currency = Column(String, nullable=False, default="INR")
    customer_name = Column(String, nullable=True)
    customer_email = Column(String, nullable=True)
    customer_phone = Column(String, nullable=True)
    delivery_address = Column(Text, nullable=True)
    payment_status = Column(String, nullable=True, index=True)
    payment_reference = Column(String, nullable=True, index=True)
    tracking_number = Column(String, nullable=True)
    tracking_url = Column(String, nullable=True)
    expected_delivery = Column(String, nullable=True)
    source = Column(String, nullable=False, default="android_app", index=True)
    raw_payload = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, nullable=False)


class OrderSnapshotItem(Base):
    __tablename__ = "order_snapshot_items"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("order_snapshots.id"), nullable=False, index=True)
    product_reference = Column(String, nullable=True, index=True)
    backend_product_id = Column(Integer, nullable=True, index=True)
    name = Column(String, nullable=False)
    qty = Column(Integer, nullable=False, default=1)
    unit_price = Column(Float, nullable=False, default=0)
    image = Column(String, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class LeadCapture(Base):
    __tablename__ = "lead_captures"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(String, index=True, nullable=True)
    source = Column(String, nullable=False, default="chat")
    intent = Column(String, nullable=False)
    message = Column(Text, nullable=False)
    contact_name = Column(String, nullable=True)
    contact_phone = Column(String, nullable=True)
    contact_email = Column(String, nullable=True)
    status = Column(String, nullable=False, default="new")
    created_at = Column(DateTime, default=utc_now, nullable=False)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token = Column(String, unique=True, nullable=False, index=True)
    token_jti = Column(String, unique=True, nullable=True, index=True)
    family_id = Column(String, nullable=True, index=True)
    parent_token_id = Column(Integer, ForeignKey("refresh_tokens.id"), nullable=True)
    replaced_by_token_id = Column(Integer, ForeignKey("refresh_tokens.id"), nullable=True)
    is_revoked = Column(Boolean, default=False, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    revoked_reason = Column(String, nullable=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    created_ip = Column(String, nullable=True)
    created_user_agent = Column(String, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    last_used_ip = Column(String, nullable=True)
    last_used_user_agent = Column(String, nullable=True)


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash = Column(String, unique=True, nullable=False, index=True)
    is_used = Column(Boolean, default=False, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class EmailVerificationToken(Base):
    __tablename__ = "email_verification_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash = Column(String, unique=True, nullable=False, index=True)
    is_used = Column(Boolean, default=False, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)


# Register local savings tables for Alembic and isolated test databases.
import savings_models  # noqa: E402, F401


class RecentlyViewedProduct(Base):
    __tablename__ = "recently_viewed_products"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    viewed_at = Column(DateTime, nullable=False, default=utc_now)


class CatalogueHomeLayout(Base):
    __tablename__ = "catalogue_home_layout"
    id = Column(Integer, primary_key=True)
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_catalogue_home_layout_singleton"),
        CheckConstraint("version >= 1", name="ck_catalogue_home_layout_version"),
    )
    version = Column(Integer, nullable=False, default=1)
    sections = Column(JSON, nullable=False)


class CatalogueCampaign(Base):
    __tablename__ = "catalogue_campaigns"
    __table_args__ = (
        CheckConstraint("version >= 1", name="ck_catalogue_campaign_version"),
        CheckConstraint("audience IN ('global','customer')", name="ck_catalogue_campaign_audience"),
        CheckConstraint("ends_at > starts_at", name="ck_catalogue_campaign_dates"),
    )
    id = Column(Integer, primary_key=True)
    version = Column(Integer, nullable=False, default=1)
    active = Column(Boolean, nullable=False, default=False)
    audience = Column(String(20), nullable=False)
    starts_at = Column(DateTime, nullable=False)
    ends_at = Column(DateTime, nullable=False)
    sort_order = Column(Integer, nullable=False, default=0)
    content = Column(JSON, nullable=False)


class CatalogueCampaignRecipient(Base):
    __tablename__ = "catalogue_campaign_recipients"
    campaign_id = Column(
        Integer, ForeignKey("catalogue_campaigns.id", ondelete="CASCADE"), primary_key=True
    )
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)


class CatalogueContentAudit(Base):
    __tablename__ = "catalogue_content_audit"
    id = Column(Integer, primary_key=True)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    resource = Column(String(20), nullable=False)
    resource_id = Column(Integer, nullable=False)
    version = Column(Integer, nullable=False)
    reason = Column(String(500), nullable=False)
    before = Column(JSON, nullable=True)
    after = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
