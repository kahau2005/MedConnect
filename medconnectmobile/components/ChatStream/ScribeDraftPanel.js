import React, { useState, useEffect } from "react";
import { View, Text, TouchableOpacity, ActivityIndicator, Alert, StyleSheet } from "react-native";
import { Feather, MaterialCommunityIcons } from "@expo/vector-icons";
import {
  canUseDraft,
  formatRoleLabel,
  formatScribeItem,
  formatSourceTimestamp,
  getFreshnessNotice,
  getSelectionCounts,
  getVisibleGroups,
  resolveItemSources,
} from "./scribeLogic";

const TONES = {
  success: { bg: "#ECFDF5", border: "#A7F3D0", text: "#047857", icon: "#059669" },
  warning: { bg: "#FFFBEB", border: "#FCD34D", text: "#92400E", icon: "#D97706" },
  danger: { bg: "#FEF2F2", border: "#FCA5A5", text: "#B91C1C", icon: "#DC2626" },
  neutral: { bg: "#F3F4F6", border: "#E5E7EB", text: "#374151", icon: "#6B7280" },
  info: { bg: "#EBF4FF", border: "#BFDBFE", text: "#1D4ED8", icon: "#0066FF" },
};

const Banner = ({ tone = "neutral", icon, title, message, live, children }) => {
  const c = TONES[tone] || TONES.neutral;
  return (
    <View
      style={[s.banner, { backgroundColor: c.bg, borderColor: c.border }]}
      accessibilityLiveRegion={live ? "polite" : undefined}
    >
      {title && (
        <View style={s.rowGap}>
          {icon && <Feather name={icon} size={15} color={c.icon} />}
          <Text style={[s.bannerTitle, { color: c.text }]}>{title}</Text>
        </View>
      )}
      {message && <Text style={[s.bannerText, { color: c.text }]}>{message}</Text>}
      {children}
    </View>
  );
};

const ActionBtn = ({ label, a11yLabel, icon, onPress, disabled, danger, loading, variant = "chip" }) => {
  const color = danger ? "#DC2626" : variant === "primary" ? "#FFFFFF" : "#0066FF";
  return (
    <TouchableOpacity
      style={[
        s.btnBase,
        variant === "primary" && s.btnPrimary,
        variant === "outline" && s.btnOutline,
        variant === "chip" && s.btnChip,
        danger && s.btnDanger,
        disabled && { opacity: 0.5 },
      ]}
      onPress={onPress}
      disabled={disabled}
      accessibilityRole="button"
      accessibilityLabel={a11yLabel || label}
      accessibilityState={{ disabled: Boolean(disabled) }}
    >
      {loading ? (
        <ActivityIndicator size="small" color={color} />
      ) : (
        <>
          {icon && <Feather name={icon} size={variant === "primary" ? 16 : 13} color={color} />}
          <Text style={[s.btnText, { color, fontSize: variant === "primary" ? 14 : 12 }]}>{label}</Text>
        </>
      )}
    </TouchableOpacity>
  );
};

const ScribeDraftPanel = ({
  scribeState,
  appliedDraft,
  disabled: externalDisabled = false,
  onGenerate,
  onResumePolling,
  onRefreshDraft,
  onToggleItem,
  onApplyDraft,
  onDismiss,
}) => {
  const [expandedSources, setExpandedSources] = useState({});
  const [showNewMessages, setShowNewMessages] = useState(false);

  const draftId = scribeState?.draft?.id ?? null;
  useEffect(() => {
    setExpandedSources({});
    setShowNewMessages(false);
  }, [draftId, scribeState?.scopeKey]);

  if (!scribeState?.allowed) return null;

  const {
    phase,
    draft,
    selectedIds = {},
    errorMessage,
    dismissing,
    checkingFreshness,
    freshnessCheckFailed,
    pendingRetryForceRegenerate,
    lastForceRegenerate,
    requestId,
  } = scribeState;

  const isBusy = phase === "submitting" || phase === "polling" || dismissing;
  const isApproved = draft?.status === "APPROVED";
  const usable = !isApproved && canUseDraft(draft, { freshnessCheckFailed });
  const actionsDisabled = isBusy || checkingFreshness || externalDisabled;
  const notice = draft && phase === "ready" ? getFreshnessNotice(draft, { freshnessCheckFailed }) : null;
  const groups = draft && phase === "ready" ? getVisibleGroups(draft.structured_payload) : [];
  const counts = draft ? getSelectionCounts(draft.structured_payload, selectedIds) : { selected: 0, total: 0 };
  const newMessages = Array.isArray(draft?.new_messages) ? draft.new_messages : [];
  const isCurrentlyApplied = Boolean(
    appliedDraft && draft?.id != null && String(appliedDraft.draftId) === String(draft.id),
  );

  const confirmDismiss = () =>
    Alert.alert(
      "Bỏ qua bản nháp?",
      isCurrentlyApplied
        ? "Bản nháp này đang được gắn vào ô triệu chứng. Nếu bỏ qua, bạn sẽ không thể duyệt bản nháp khi lưu và cần hoàn tác hoặc chuyển sang lưu thủ công."
        : "Bản nháp này sẽ được đánh dấu đã bỏ qua. Nội dung nhập tay vẫn được giữ nguyên.",
      [
        { text: "Hủy", style: "cancel" },
        { text: "Bỏ qua", style: "destructive", onPress: onDismiss },
      ],
    );

  return (
    <View style={s.card}>
      <View style={s.header}>
        <View style={[s.rowGap, { flexShrink: 1, minWidth: 0 }]}>
          <MaterialCommunityIcons name="text-box-search-outline" size={18} color="#0066FF" />
          <Text style={s.title}>Ghi chú AI từ hội thoại</Text>
        </View>
        {draft?.version_number != null && phase === "ready" && (
          <View style={s.versionBadge}>
            <Text style={s.versionText}>v{draft.version_number}</Text>
          </View>
        )}
      </View>

      {phase === "idle" && (
        <View style={s.colGap}>
          <Text style={s.muted}>Chỉ tạo khi bạn yêu cầu. AI không tự lưu hay ghi đè nội dung nhập tay.</Text>
          <ActionBtn label="Tạo ghi chú từ chat" icon="edit-3" variant="primary" onPress={() => onGenerate(false)} disabled={externalDisabled} />
        </View>
      )}

      {(phase === "submitting" || phase === "polling") && (
        <View style={s.statusBox} accessibilityLiveRegion="polite" accessible>
          <ActivityIndicator size="small" color="#0066FF" />
          <View style={{ flex: 1, minWidth: 0, gap: 2 }}>
            <Text style={s.statusTitle}>
              {phase === "submitting" ? "Đang gửi yêu cầu..." : "Đang soạn bản nháp từ hội thoại..."}
            </Text>
            <Text style={s.muted}>Bạn vẫn có thể nhập triệu chứng thủ công trong lúc chờ.</Text>
          </View>
        </View>
      )}

      {phase === "timeout" && (
        <Banner
          tone="warning"
          icon="clock"
          title="Đang xử lý lâu hơn dự kiến"
          message={errorMessage || "Hết thời gian chờ trên thiết bị. Yêu cầu trên máy chủ không bị hủy."}
        >
          <View style={s.actions}>
            <ActionBtn label="Kiểm tra lại" a11yLabel="Kiểm tra lại trạng thái bản nháp" icon="refresh-cw" variant="outline" onPress={onResumePolling} disabled={externalDisabled} />
            <ActionBtn label="Tạo lại" a11yLabel="Tạo lại bản nháp" variant="chip" onPress={() => onGenerate(true)} disabled={externalDisabled} />
          </View>
        </Banner>
      )}

      {(phase === "failed" || phase === "error") && (
        <Banner
          tone="danger"
          icon="alert-circle"
          title="Không thể tạo bản nháp"
          message={errorMessage || "Vui lòng thử lại hoặc tiếp tục nhập tay."}
        >
          <View style={s.actions}>
            {requestId != null && phase === "error" && (
              <ActionBtn label="Kiểm tra lại" icon="refresh-cw" variant="outline" onPress={onResumePolling} disabled={externalDisabled} />
            )}
            <ActionBtn
              label="Thử lại"
              a11yLabel="Thử tạo lại bản nháp"
              variant="outline"
              onPress={() => onGenerate(pendingRetryForceRegenerate ?? Boolean(lastForceRegenerate))}
              disabled={externalDisabled}
            />
          </View>
        </Banner>
      )}

      {phase === "dismissed" && (
        <Banner
          tone="neutral"
          message={`Đã bỏ qua bản nháp${draft?.version_number != null ? ` v${draft.version_number}` : ""}. Nội dung nhập tay được giữ nguyên.`}
        >
          <View style={s.actions}>
            <ActionBtn label="Tạo bản nháp mới" icon="edit-3" variant="outline" onPress={() => onGenerate(false)} disabled={externalDisabled} />
          </View>
        </Banner>
      )}

      {phase === "ready" && draft && (
        <View style={s.colGap}>
          {errorMessage && <Banner tone="danger" message={errorMessage} />}

          {isApproved && (
            <Banner
              tone="info"
              icon="lock"
              title="Bản nháp đã duyệt (chỉ xem)"
              message="Bản nháp này đã được lưu cùng hồ sơ. Không thể chỉnh sửa chọn mục hoặc bỏ qua."
            />
          )}

          <View style={s.metaBar}>
            {!isApproved && (
              <Text style={s.summary}>Đã chọn {counts.selected}/{counts.total} mục</Text>
            )}
            <View style={s.actions}>
              <ActionBtn label="Kiểm tra" a11yLabel="Kiểm tra lại độ mới nguồn" icon="refresh-cw" onPress={onRefreshDraft} disabled={actionsDisabled} loading={checkingFreshness} />
              {isApproved ? (
                <ActionBtn label="Tạo bản nháp mới" a11yLabel="Tạo bản nháp mới từ hội thoại" icon="edit-3" onPress={() => onGenerate(false)} disabled={actionsDisabled} />
              ) : (
                <>
                  <ActionBtn label="Tạo lại" a11yLabel="Tạo lại nội dung bản nháp" icon="rotate-cw" onPress={() => onGenerate(true)} disabled={actionsDisabled} />
                  <ActionBtn label="Bỏ qua" a11yLabel="Bỏ qua bản nháp" icon="trash-2" onPress={confirmDismiss} disabled={actionsDisabled} danger />
                </>
              )}
            </View>
          </View>

          {notice && (
            <Banner
              tone={notice.tone}
              icon={notice.level === "CURRENT" ? "check-circle" : notice.blocked ? "alert-triangle" : "info"}
              title={notice.title}
              message={notice.message}
              live
            >
              {notice.level === "NEW_MESSAGES" && newMessages.length > 0 && (
                <View style={{ marginTop: 4 }}>
                  <TouchableOpacity
                    onPress={() => setShowNewMessages((v) => !v)}
                    style={s.inlineToggle}
                    accessibilityRole="button"
                    accessibilityState={{ expanded: showNewMessages }}
                  >
                    <Text style={[s.inlineToggleText, { color: TONES.warning.text }]}>
                      {showNewMessages ? "Ẩn tin nhắn mới" : `Xem ${newMessages.length} tin nhắn mới`}
                    </Text>
                    <Feather name={showNewMessages ? "chevron-up" : "chevron-down"} size={14} color={TONES.warning.text} />
                  </TouchableOpacity>
                  {showNewMessages && (
                    <View style={s.subList}>
                      {newMessages.map((msg, idx) => (
                        <View key={`new-${idx}`} style={[s.subCard, { borderColor: "#FDE68A" }]}>
                          <View style={s.metaRow}>
                            <Text style={s.subRole}>{formatRoleLabel(msg?.role)}</Text>
                            {formatSourceTimestamp(msg?.created_at) !== "" && (
                              <Text style={s.subTime}>{formatSourceTimestamp(msg?.created_at)}</Text>
                            )}
                          </View>
                          <Text style={s.subText}>{String(msg?.text ?? "")}</Text>
                        </View>
                      ))}
                    </View>
                  )}
                </View>
              )}
            </Banner>
          )}

          {groups.length === 0 ? (
            <View style={s.itemCard}>
              <Text style={s.muted}>Không trích xuất được mục ghi chú nào có căn cứ từ hội thoại hiện tại.</Text>
            </View>
          ) : (
            groups.map((group) => (
              <View key={group.key} style={{ gap: 6 }}>
                <View style={s.groupHeader}>
                  <Text style={s.groupTitle}>{group.label} ({group.items.length})</Text>
                  {group.badge && (
                    <Text style={[s.badge, group.tone === "warning" && { backgroundColor: TONES.warning.bg, color: TONES.warning.text }]}>
                      {group.badge}
                    </Text>
                  )}
                </View>
                {group.items.map((item, idx) => {
                  const id = item?.id != null ? String(item.id) : `${group.key}-${idx}`;
                  const isReminder = !group.selectable;
                  const canSelect = !isApproved && group.selectable && item?.id != null && String(item.id).trim() !== "";
                  const checked = canSelect && Boolean(selectedIds[id]);
                  const disabled = !canSelect || !usable || actionsDisabled;
                  const fmt = formatScribeItem(item, group.key);
                  const sources = resolveItemSources(item, draft.sources);
                  const sKey = `${group.key}:${id}`;
                  const expanded = Boolean(expandedSources[sKey]);

                  return (
                    <View key={sKey} style={[s.itemCard, isReminder && s.reminderCard, !usable && !isReminder && !isApproved && { opacity: 0.72 }]}>
                      <View style={s.itemRow}>
                        {canSelect ? (
                          <TouchableOpacity
                            style={{ padding: 2 }}
                            onPress={() => onToggleItem(id)}
                            disabled={disabled}
                            accessibilityRole="checkbox"
                            accessibilityState={{ checked, disabled }}
                            accessibilityLabel={fmt.isDenied ? `${fmt.title} (Phủ nhận)` : fmt.title}
                          >
                            <MaterialCommunityIcons
                              name={checked ? "checkbox-marked" : "checkbox-blank-outline"}
                              size={22}
                              color={disabled ? "#9CA3AF" : checked ? "#0066FF" : "#6B7280"}
                            />
                          </TouchableOpacity>
                        ) : (
                          <Feather name={isReminder ? "help-circle" : "file-text"} size={17} color="#6B7280" style={{ padding: 3 }} />
                        )}

                        <View style={{ flex: 1, minWidth: 0, gap: 4 }}>
                          <Text style={[s.itemTitle, isReminder && { color: "#374151" }, fmt.isDenied && { color: "#991B1B" }]}>
                            {fmt.title}
                          </Text>
                          {fmt.badges.length > 0 && (
                            <View style={s.wrapRow}>
                              {fmt.badges.map((b) => (
                                <Text key={b.key} style={[s.badge, { backgroundColor: (TONES[b.tone] || TONES.neutral).bg, color: (TONES[b.tone] || TONES.neutral).text }]}>
                                  {b.label}
                                </Text>
                              ))}
                            </View>
                          )}
                          {fmt.details.map((d) => (
                            <Text key={d.key} style={s.detailLine}>
                              <Text style={s.detailLabel}>{d.label}: </Text>{d.value}
                            </Text>
                          ))}
                          <TouchableOpacity
                            style={s.inlineToggle}
                            onPress={() => setExpandedSources((p) => ({ ...p, [sKey]: !p[sKey] }))}
                            accessibilityRole="button"
                            accessibilityState={{ expanded }}
                            accessibilityLabel={`${expanded ? "Ẩn" : "Xem"} nguồn đối chiếu (${sources.length})`}
                          >
                            <Feather name={expanded ? "chevron-up" : "chevron-down"} size={14} color="#0066FF" />
                            <Text style={s.inlineToggleText}>{expanded ? "Ẩn nguồn" : `Xem nguồn (${sources.length})`}</Text>
                          </TouchableOpacity>
                          {expanded && (
                            <View style={s.subList}>
                              {sources.length === 0 ? (
                                <Text style={s.muted}>Không có nguồn đối chiếu.</Text>
                              ) : (
                                sources.map((src, i) => (
                                  <View key={`${sKey}-${src.ref}-${i}`} style={[s.subCard, src.isChanged && { backgroundColor: TONES.danger.bg, borderColor: TONES.danger.border }]}>
                                    <View style={s.metaRow}>
                                      <Text style={s.subRole}>[{src.ref}] {src.roleLabel}</Text>
                                      <View style={s.wrapRow}>
                                        {src.timeLabel !== "" && <Text style={s.subTime}>{src.timeLabel}</Text>}
                                        <Text style={[s.statusPill, src.isChanged && { backgroundColor: "#FEE2E2", color: TONES.danger.text }]}>
                                          {src.statusLabel}
                                        </Text>
                                      </View>
                                    </View>
                                    <Text style={[s.subText, src.isDeleted && { fontStyle: "italic", color: TONES.danger.text }]}>{src.text}</Text>
                                  </View>
                                ))
                              )}
                            </View>
                          )}
                        </View>
                      </View>
                    </View>
                  );
                })}
              </View>
            ))
          )}
          {!isApproved && groups.length > 0 && counts.total === 0 && (
            <Text style={s.muted}>Chỉ có câu hỏi nhắc lại — không áp dụng vào ô triệu chứng.</Text>
          )}
          {!isApproved && counts.total > 0 && typeof onApplyDraft === "function" && (
            <ActionBtn
              label={
                counts.selected > 0
                  ? `Áp dụng vào triệu chứng (${counts.selected})`
                  : "Áp dụng vào triệu chứng"
              }
              a11yLabel={`Áp dụng ${counts.selected} mục đã chọn vào ô triệu chứng`}
              icon="check-square"
              variant="primary"
              onPress={onApplyDraft}
              disabled={!usable || actionsDisabled || counts.selected === 0}
            />
          )}
        </View>
      )}
    </View>
  );
};

const s = StyleSheet.create({
  card: { backgroundColor: "#F9FAFB", borderWidth: 1, borderColor: "#E5E7EB", borderRadius: 14, padding: 12, marginBottom: 16, gap: 8 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 },
  rowGap: { flexDirection: "row", alignItems: "center", gap: 6 },
  colGap: { gap: 10 },
  wrapRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 6 },
  title: { fontSize: 14, fontWeight: "700", color: "#111827", flexShrink: 1 },
  versionBadge: { backgroundColor: "#EBF4FF", paddingHorizontal: 8, paddingVertical: 2, borderRadius: 10 },
  versionText: { fontSize: 12, fontWeight: "700", color: "#0066FF" },
  muted: { fontSize: 12, color: "#6B7280", lineHeight: 17 },
  statusBox: { flexDirection: "row", alignItems: "center", gap: 10, backgroundColor: "#EBF4FF", borderRadius: 10, padding: 12 },
  statusTitle: { fontSize: 13, fontWeight: "600", color: "#1D4ED8" },
  banner: { borderWidth: 1, borderRadius: 10, padding: 10, gap: 6 },
  bannerTitle: { fontSize: 13, fontWeight: "700", flex: 1, flexShrink: 1 },
  bannerText: { fontSize: 12, lineHeight: 17 },
  actions: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 8 },
  btnBase: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 5, borderRadius: 8, paddingVertical: 7, paddingHorizontal: 11 },
  btnPrimary: { backgroundColor: "#0066FF", borderRadius: 10, paddingVertical: 11 },
  btnOutline: { backgroundColor: "#FFFFFF", borderWidth: 1, borderColor: "#0066FF" },
  btnChip: { backgroundColor: "#EBF4FF" },
  btnDanger: { backgroundColor: "#FEF2F2" },
  btnText: { fontWeight: "600" },
  metaBar: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 8 },
  summary: { fontSize: 12, fontWeight: "600", color: "#374151" },
  groupHeader: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 6 },
  groupTitle: { fontSize: 13, fontWeight: "700", color: "#111827", flexShrink: 1 },
  badge: { fontSize: 11, fontWeight: "600", color: "#4B5563", backgroundColor: "#E5E7EB", borderRadius: 6, paddingHorizontal: 6, paddingVertical: 2, overflow: "hidden" },
  itemCard: { backgroundColor: "#FFFFFF", borderWidth: 1, borderColor: "#E5E7EB", borderRadius: 10, padding: 10 },
  reminderCard: { backgroundColor: "#F3F4F6", borderStyle: "dashed" },
  itemRow: { flexDirection: "row", alignItems: "flex-start", gap: 8 },
  itemTitle: { fontSize: 13, fontWeight: "600", color: "#111827", lineHeight: 18 },
  detailLine: { fontSize: 12, color: "#374151", lineHeight: 17 },
  detailLabel: { fontWeight: "600", color: "#4B5563" },
  inlineToggle: { flexDirection: "row", alignItems: "center", alignSelf: "flex-start", gap: 4, paddingVertical: 3 },
  inlineToggleText: { fontSize: 12, fontWeight: "600", color: "#0066FF" },
  subList: { marginTop: 4, gap: 6 },
  subCard: { backgroundColor: "#F9FAFB", borderWidth: 1, borderColor: "#E5E7EB", borderRadius: 8, padding: 8, gap: 3 },
  metaRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 6 },
  subRole: { fontSize: 11, fontWeight: "700", color: "#374151" },
  subTime: { fontSize: 11, color: "#6B7280" },
  statusPill: { fontSize: 10, fontWeight: "700", color: "#4B5563", backgroundColor: "#E5E7EB", borderRadius: 5, paddingHorizontal: 5, paddingVertical: 1, overflow: "hidden" },
  subText: { fontSize: 12, color: "#111827", lineHeight: 17 },
});

export default ScribeDraftPanel;
