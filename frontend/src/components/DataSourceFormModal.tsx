/* ════════════════════════════════════════════
 *  DataSourceFormModal — 添加数据源对话框
 *
 *  包含: db_type/host/port/database/username/password/description 字段
 *       + 认证库 auth_source (仅 hasAuthSource 的类型显示)
 *       + 时区 AutoComplete combobox
 *       + "测试连通性" probe 按钮 + 状态机
 *       + 确定按钮置灰 (需先 probe ok 或 probe need-tz 且填了时区)
 * ════════════════════════════════════════════ */

import React, { useEffect, useState } from "react";
import {
  AutoComplete,
  Button,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Tooltip,
  message,
} from "antd";
import { CheckCircleFilled, CloseCircleFilled } from "@ant-design/icons";
import * as api from "@/api";
import type { DbType } from "@/types";
import { DB_TYPE_META } from "@/types";

/* ── 时区选项: 由 Intl.supportedValuesOf 动态生成 ── */
const TZ_OPTIONS: { value: string }[] =
  typeof Intl !== "undefined" && typeof Intl.supportedValuesOf === "function"
    ? Intl.supportedValuesOf("timeZone").map((tz) => ({ value: tz }))
    : [];

/* ── probe 状态机类型 ── */
type ProbeStatus = "idle" | "probing" | "ok" | "need-tz" | "fail";

interface ProbeState {
  status: ProbeStatus;
  reason?: string;
}

/* ── FastAPI 422 的 detail 是 [{ msg, type, loc }] 数组, 取首条 msg 转可读文本; 其余按字符串 ── */
interface ValidationIssue {
  msg?: string;
}

function normalizeErrorDetail(detail: unknown, fallback: string): string {
  if (Array.isArray(detail)) {
    return (detail[0] as ValidationIssue | undefined)?.msg ?? fallback;
  }
  return typeof detail === "string" && detail ? detail : fallback;
}

/* ── 认证库留空即不指定 (后端按 admin 处理): 空值省略该键, JSON null 会被后端 422 拒绝 ── */
function withOptionalAuthSource(
  body: Record<string, unknown>,
  raw: unknown,
): Record<string, unknown> {
  const authSource = typeof raw === "string" ? raw.trim() : "";
  if (authSource) body.auth_source = authSource;
  else delete body.auth_source;
  return body;
}

/* ── 组件 Props ── */
export interface DataSourceFormModalProps {
  open: boolean;
  activeNsId: number | null;
  onCancel: () => void;
  onSubmitted: () => void; // 成功添加后由父组件触发刷新
}

const DataSourceFormModal: React.FC<DataSourceFormModalProps> = ({
  open,
  activeNsId,
  onCancel,
  onSubmitted,
}) => {
  const [form] = Form.useForm();
  /* 监听 db_type 用于 Oracle Service Name label / 认证库可见性 */
  const dbType = Form.useWatch<string>("db_type", form);
  /* 当前类型元信息: 决定认证库输入框是否渲染 */
  const meta = dbType ? DB_TYPE_META[dbType as DbType] : undefined;
  /* 监听时区字段, 用于 canSubmit 计算 */
  const timezoneValue = Form.useWatch<string>("timezone", form);

  const [probeState, setProbeState] = useState<ProbeState>({ status: "idle" });
  const [probing, setProbing] = useState(false);

  /* ── modal 打开/关闭时重置状态 ── */
  useEffect(() => {
    if (!open) {
      setProbeState({ status: "idle" });
      setProbing(false);
    }
  }, [open]);

  /* ── probe 连通但测不出时区 (need-tz): 焦点跳时区框 (design 组件F) ── */
  useEffect(() => {
    if (probeState.status === "need-tz") {
      document.getElementById("timezone")?.focus();
    }
  }, [probeState.status]);

  /* ── 选择 db_type 自动填充默认端口 ── */
  const handleValuesChange = (changed: Record<string, unknown>) => {
    if (changed.db_type) {
      const changedMeta = DB_TYPE_META[changed.db_type as DbType];
      if (changedMeta) form.setFieldValue("port", changedMeta.defaultPort);
      /* 认证库只属于 hasAuthSource 的类型: 换到其他类型时清掉残留值, 防误提交 */
      if (!changedMeta?.hasAuthSource) form.setFieldValue("auth_source", undefined);
    }
    /* 时区有值后, 从 need-tz 状态恢复为可提交 (不改 probe 结果本身) */
  };

  /* ── 测试连通性 ── */
  const handleProbe = async () => {
    if (!activeNsId) return;
    try {
      await form.validateFields([
        "db_type", "host", "port", "database", "username", "password", "auth_source",
      ]);
    } catch {
      return; // 表单校验失败, 不发请求
    }

    const vals = form.getFieldsValue([
      "db_type", "host", "port", "database", "username", "password", "auth_source",
    ]);
    // probe body 不含 timezone (L1 契约锁定)
    const body = withOptionalAuthSource(
      {
        db_type: vals.db_type,
        host: vals.host,
        port: vals.port,
        database: vals.database,
        username: vals.username,
        password: vals.password,
      },
      vals.auth_source,
    );

    setProbing(true);
    setProbeState({ status: "probing" });
    try {
      const res = await api.probeDatasource(activeNsId, body);
      if (res.connected && res.detected_timezone) {
        form.setFieldValue("timezone", res.detected_timezone);
        setProbeState({ status: "ok" });
      } else if (res.connected && !res.detected_timezone) {
        setProbeState({ status: "need-tz" });
      } else {
        setProbeState({
          status: "fail",
          reason: res.failure_reason ?? "连接失败",
        });
      }
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: unknown } }; message?: string };
      setProbeState({
        status: "fail",
        reason: normalizeErrorDetail(
          err?.response?.data?.detail,
          err?.message ?? "连接失败",
        ),
      });
    } finally {
      setProbing(false);
    }
  };

  /* ── 确定按钮是否可点 (ok/need-tz 均要求时区非空, 防止 ok 态清空时区绕过校验) ── */
  const canSubmit =
    !!timezoneValue &&
    (probeState.status === "ok" || probeState.status === "need-tz");

  /* ── 提交表单 ── */
  const handleOk = async () => {
    if (!activeNsId) return;
    try {
      /* 校验失败由 antd 在表单内展示错误, 这里不再弹 toast */
      const vals = await form.validateFields();
      await api.addDataSource(
        activeNsId,
        withOptionalAuthSource({ ...vals }, vals.auth_source),
      );
      message.success("数据源添加成功");
      form.resetFields();
      setProbeState({ status: "idle" });
      onSubmitted();
    } catch (e: unknown) {
      // 表单校验失败 (antd errorFields): 错误已就地展示, 不弹 toast
      const err = e as {
        errorFields?: unknown;
        response?: { data?: { detail?: unknown } };
      };
      if (err?.errorFields) return;
      const detail = normalizeErrorDetail(
        err?.response?.data?.detail,
        "连接失败, 请检查连接信息",
      );
      message.error(`数据源添加失败: ${detail}`);
    }
  };

  /* ── 取消 ── */
  const handleCancel = () => {
    form.resetFields();
    setProbeState({ status: "idle" });
    onCancel();
  };

  return (
    <Modal
      title="添加数据源"
      open={open}
      onCancel={handleCancel}
      destroyOnHidden
      footer={
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          {/* 左下: 测试连通性 + 结果图标 */}
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Button onClick={handleProbe} loading={probing} data-testid="probe-btn">
              测试连通性
            </Button>
            {(probeState.status === "ok" || probeState.status === "need-tz") && (
              <Tooltip title={probeState.status === "need-tz" ? "已连接，请选择时区" : "连接成功"}>
                <CheckCircleFilled style={{ color: "#52c41a", fontSize: 18 }} data-testid="probe-ok" />
              </Tooltip>
            )}
            {probeState.status === "fail" && (
              <Tooltip title={probeState.reason}>
                <CloseCircleFilled style={{ color: "#ff4d4f", fontSize: 18 }} data-testid="probe-fail" />
              </Tooltip>
            )}
          </div>
          {/* 右下: 取消 / 确定, 与测试连通性按钮平齐 */}
          <div>
            <Button onClick={handleCancel}>取消</Button>
            <Button type="primary" onClick={handleOk} disabled={!canSubmit} style={{ marginLeft: 8 }}>
              确定
            </Button>
          </div>
        </div>
      }
    >
      <Form
        form={form}
        layout="vertical"
        onValuesChange={handleValuesChange}
      >
        <Form.Item name="db_type" label="类型" rules={[{ required: true }]}>
          <Select
            options={Object.entries(DB_TYPE_META).map(([v, m]) => ({
              value: v,
              label: m.label,
            }))}
          />
        </Form.Item>

        <Form.Item
          name="host"
          label="主机"
          tooltip={meta?.hostHint}
          rules={[{ required: true, whitespace: true }]}
        >
          <Input placeholder="localhost" />
        </Form.Item>

        <Form.Item name="port" label="端口" rules={[{ required: true }]}>
          <InputNumber style={{ width: "100%" }} />
        </Form.Item>

        {/* Oracle 的 database 字段含义是 Service Name */}
        <Form.Item
          name="database"
          label={dbType === "oracle" ? "Service Name" : "数据库"}
          tooltip={
            dbType === "oracle" ? "Oracle Service Name, 例如 orclpdb" : undefined
          }
          rules={[{ required: true }]}
        >
          <Input placeholder={dbType === "oracle" ? "orclpdb" : undefined} />
        </Form.Item>

        <Form.Item name="username" label="用户名" rules={[{ required: true }]}>
          <Input />
        </Form.Item>

        <Form.Item name="password" label="密码" rules={[{ required: true }]}>
          <Input.Password />
        </Form.Item>

        {/* 认证库: 仅 hasAuthSource 的类型渲染; 留空由后端按 admin 处理 */}
        {meta?.hasAuthSource && (
          <Form.Item
            name="auth_source"
            label="认证库"
            tooltip="账号所在的认证数据库, 不填默认 admin"
          >
            <Input placeholder="admin" />
          </Form.Item>
        )}

        <Form.Item
          name="description"
          label="用途描述"
          tooltip="这个库存什么数据, 便于 AI 理解 (选填)"
        >
          <Input.TextArea rows={2} placeholder="例: 订单交易库 / 设备运维数据" />
        </Form.Item>

        {/* 时区 combobox */}
        <Form.Item
          name="timezone"
          label="时区"
          tooltip="probe 成功后自动填入; 无法检测时手动选择"
        >
          <AutoComplete
            options={TZ_OPTIONS}
            placeholder="Start typing..."
            filterOption={(input, opt) =>
              (opt?.value as string)
                .toLowerCase()
                .includes(input.toLowerCase())
            }
            data-testid="timezone-input"
          />
        </Form.Item>

        {/* need-tz 引导: 连通但测不出时区, 提示手动选择 */}
        {probeState.status === "need-tz" && !timezoneValue && (
          <div style={{ color: "red", marginBottom: 8 }}>
            必须选择时区
          </div>
        )}
      </Form>
    </Modal>
  );
};

export default DataSourceFormModal;
