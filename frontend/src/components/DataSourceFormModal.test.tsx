import { describe, it, expect, vi, beforeEach, type Mock } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { message } from "antd";

// 隔离测试: mock @/api 模块 (组件行为测试), 与 datasourceApi.test.ts 的 axios 传输层 L1 契约测试互补
vi.mock("@/api", () => ({
  probeDatasource: vi.fn(),
  addDataSource: vi.fn(),
}));

import { addDataSource, probeDatasource } from "@/api";
import DataSourceFormModal from "./DataSourceFormModal";

const mockProbe = probeDatasource as unknown as Mock;
const mockAdd = addDataSource as unknown as Mock;

/** 文本字段按 antd 生成的 id = 字段名 填值 (找不到即 throw, 防静默降级) */
function setById(id: string, value: string) {
  const el = document.getElementById(id) as HTMLInputElement | null;
  if (!el) throw new Error(`field #${id} not found`);
  fireEvent.change(el, { target: { value } });
}

/** 打开 db_type 下拉并按 title 选中; 找不到即 throw (防 antd DOM 变动致静默 no-op → 测试假绿) */
function selectDbType(label: string) {
  const dbTypeCombobox = document.querySelector<HTMLElement>("#db_type");
  if (!dbTypeCombobox) throw new Error("db_type Select input not found");
  fireEvent.mouseDown(dbTypeCombobox);
  const option = document.querySelector<HTMLElement>(
    `.ant-select-item-option[title="${label}"]`,
  );
  if (!option) throw new Error(`db_type option "${label}" not rendered`);
  fireEvent.click(option);
}

/** 填连接字段 (默认 MySQL), 使 handleProbe 的 validateFields([连接字段]) 通过 */
function fillConnectionFields() {
  selectDbType("MySQL");
  setById("host", "localhost");
  setById("port", "3306");
  setById("database", "shop_db");
  setById("username", "u");
  setById("password", "p");
}

/** 填 MongoDB 连接字段 (副本集地址用单节点亦可) */
function fillMongoFields() {
  selectDbType("MongoDB");
  setById("host", "mongo-a.internal");
  setById("port", "27017");
  setById("database", "orders_db");
  setById("username", "ro_user");
  setById("password", "p");
}

function renderModal(overrides: Partial<React.ComponentProps<typeof DataSourceFormModal>> = {}) {
  const onCancel = vi.fn();
  const onSubmitted = vi.fn();
  render(
    <DataSourceFormModal
      open={true}
      activeNsId={3}
      onCancel={onCancel}
      onSubmitted={onSubmitted}
      {...overrides}
    />,
  );
  return { onCancel, onSubmitted };
}

/** 取「确定」按钮 (antd footer primary 按钮; antd 会在两个中文字间插空格→"确 定", 故用正则) */
function getOkButton(): HTMLButtonElement {
  return screen.getByRole("button", { name: /确\s*定/ }) as HTMLButtonElement;
}

describe("DataSourceFormModal 状态机", () => {
  beforeEach(() => vi.clearAllMocks());

  it("初始态: 确定按钮置灰", () => {
    renderModal();
    expect(getOkButton()).toBeDisabled();
  });

  it("probe ok (含 detected_timezone): 时区回填 + 确定可点", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: true,
      detected_timezone: "Asia/Shanghai",
      failure_reason: null,
    });
    renderModal();
    fillConnectionFields();
    fireEvent.click(screen.getByTestId("probe-btn"));

    await waitFor(() => expect(mockProbe).toHaveBeenCalledTimes(1));
    // probe body 契约: 含真实填入的连接字段(证明 Select/输入生效) 且不含 timezone(后端 DataSourceProbeIn)
    const probeBody = mockProbe.mock.calls[0][1];
    expect(probeBody).toMatchObject({ db_type: "mysql", host: "localhost", database: "shop_db" });
    expect(probeBody).not.toHaveProperty("timezone");
    // 时区回填
    await waitFor(() => {
      const tz = document.getElementById("timezone") as HTMLInputElement | null;
      expect(tz?.value).toBe("Asia/Shanghai");
    });
    // 确定可点
    await waitFor(() => expect(getOkButton()).not.toBeDisabled());
  });

  it("probe need-tz (detected_timezone=null): 红字提示 + 确定置灰, 选时区后恢复", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: true,
      detected_timezone: null,
      failure_reason: null,
    });
    renderModal();
    fillConnectionFields();
    fireEvent.click(screen.getByTestId("probe-btn"));

    await waitFor(() => expect(screen.getByText("必须选择时区")).toBeInTheDocument());
    expect(getOkButton()).toBeDisabled();

    // 手动选时区 → 红字消失 + 确定可点
    const tz = document.getElementById("timezone") as HTMLInputElement;
    fireEvent.change(tz, { target: { value: "Asia/Shanghai" } });

    await waitFor(() => expect(screen.queryByText("必须选择时区")).not.toBeInTheDocument());
    await waitFor(() => expect(getOkButton()).not.toBeDisabled());
  });

  it("probe fail (connected=false): 显示 failure_reason + 确定置灰", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: false,
      detected_timezone: null,
      failure_reason: "Access denied",
    });
    renderModal();
    fillConnectionFields();
    fireEvent.click(screen.getByTestId("probe-btn"));

    // tooltip 内容在 hover 后才挂载
    await waitFor(() => expect(screen.getByTestId("probe-fail")).toBeInTheDocument());
    fireEvent.mouseEnter(screen.getByTestId("probe-fail"));
    await waitFor(() => expect(screen.getByText("Access denied")).toBeInTheDocument());
    expect(getOkButton()).toBeDisabled();
  });

  it("probe need-tz: 焦点跳时区框 (design 组件F)", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: true,
      detected_timezone: null,
      failure_reason: null,
    });
    renderModal();
    fillConnectionFields();
    fireEvent.click(screen.getByTestId("probe-btn"));

    await waitFor(() => expect(screen.getByText("必须选择时区")).toBeInTheDocument());
    const tz = document.getElementById("timezone") as HTMLInputElement;
    await waitFor(() => expect(document.activeElement).toBe(tz));
  });

  it("probe ok 后清空时区: 确定重新置灰 (防 ok 态绕过时区校验)", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: true,
      detected_timezone: "Asia/Shanghai",
      failure_reason: null,
    });
    renderModal();
    fillConnectionFields();
    fireEvent.click(screen.getByTestId("probe-btn"));

    // ok 态时区自动回填 + 确定可点
    await waitFor(() => expect(getOkButton()).not.toBeDisabled());

    // 手动清空时区 → 确定重新置灰 (canSubmit 统一要求时区非空)
    const tz = document.getElementById("timezone") as HTMLInputElement;
    fireEvent.change(tz, { target: { value: "" } });

    await waitFor(() => expect(getOkButton()).toBeDisabled());
  });
});

describe("DataSourceFormModal 认证库与错误提示", () => {
  beforeEach(() => vi.clearAllMocks());

  it("MongoDB: 显示认证库输入框, probe body 携带 auth_source", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: false,
      detected_timezone: null,
      failure_reason: "Access denied",
    });
    renderModal();
    fillMongoFields();
    setById("auth_source", "auth_db");
    fireEvent.click(screen.getByTestId("probe-btn"));

    await waitFor(() => expect(mockProbe).toHaveBeenCalledTimes(1));
    expect(mockProbe.mock.calls[0][1]).toMatchObject({
      db_type: "mongodb",
      auth_source: "auth_db",
    });
  });

  it("MySQL: 不显示认证库输入框", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: false,
      detected_timezone: null,
      failure_reason: "Access denied",
    });
    renderModal();
    // 先为 MongoDB 填认证库, 再切到 MySQL: 该值不得残留进 MySQL 的 probe body
    fillMongoFields();
    setById("auth_source", "auth_db");
    selectDbType("MySQL");
    expect(document.getElementById("auth_source")).toBeNull();

    fireEvent.click(screen.getByTestId("probe-btn"));
    await waitFor(() => expect(mockProbe).toHaveBeenCalledTimes(1));
    expect(mockProbe.mock.calls[0][1]).not.toHaveProperty("auth_source");
  });

  it("MongoDB: 认证库输入后清空, probe body 不含 auth_source", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: false,
      detected_timezone: null,
      failure_reason: "Access denied",
    });
    renderModal();
    fillMongoFields();
    setById("auth_source", "auth_db"); // 先输入
    setById("auth_source", ""); // 再清空
    fireEvent.click(screen.getByTestId("probe-btn"));

    await waitFor(() => expect(mockProbe).toHaveBeenCalledTimes(1));
    // 空认证库必须省略该键: 后端对 JSON null 直接 422, 空串虽可用但不必发送
    expect(mockProbe.mock.calls[0][1]).not.toHaveProperty("auth_source");
  });

  it("主机为纯空白: 不发 probe 请求并显示校验提示", async () => {
    renderModal();
    selectDbType("MySQL");
    setById("host", "   ");
    setById("port", "3306");
    setById("database", "shop_db");
    setById("username", "u");
    setById("password", "p");
    fireEvent.click(screen.getByTestId("probe-btn"));

    await waitFor(() => {
      const error = document.querySelector(".ant-form-item-explain-error");
      expect(error?.textContent).toBeTruthy();
    });
    expect(mockProbe).not.toHaveBeenCalled();
  });

  it("probe 请求被 422 拒绝 (detail 为数组): 显示首条 msg", async () => {
    mockProbe.mockRejectedValueOnce({
      response: {
        data: { detail: [{ msg: "host 不能为空", type: "value_error" }] },
      },
    });
    renderModal();
    fillMongoFields();
    fireEvent.click(screen.getByTestId("probe-btn"));

    // tooltip 内容在 hover 后才挂载
    await waitFor(() => expect(screen.getByTestId("probe-fail")).toBeInTheDocument());
    fireEvent.mouseEnter(screen.getByTestId("probe-fail"));
    await waitFor(() =>
      expect(screen.getByText("host 不能为空")).toBeInTheDocument(),
    );
  });

  it("提交请求被 422 拒绝 (detail 为数组): 提示首条 msg, 认证库清空后不传该键", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: true,
      detected_timezone: "Asia/Shanghai",
      failure_reason: null,
    });
    mockAdd.mockRejectedValueOnce({
      response: { data: { detail: [{ msg: "auth_source 超长", type: "value_error" }] } },
    });
    const errSpy = vi.spyOn(message, "error");
    try {
      renderModal();
      fillMongoFields();
      setById("auth_source", "auth_db"); // 先输入再清空: 表单值可能是 undefined / null / ""
      setById("auth_source", "");
      fireEvent.click(screen.getByTestId("probe-btn"));
      await waitFor(() => expect(getOkButton()).not.toBeDisabled());

      fireEvent.click(getOkButton());
      await waitFor(() => expect(mockAdd).toHaveBeenCalledTimes(1));
      // 提交 body 同样不得携带 auth_source 键 (null 会被后端 422, 空串无意义)
      expect(mockAdd.mock.calls[0][1]).not.toHaveProperty("auth_source");
      // 数组 detail 取首条 msg, 不得渲染成 [object Object]
      await waitFor(() =>
        expect(errSpy).toHaveBeenCalledWith("数据源添加失败: auth_source 超长"),
      );
      await waitFor(() =>
        expect(screen.getByText("数据源添加失败: auth_source 超长")).toBeInTheDocument(),
      );
    } finally {
      errSpy.mockRestore();
    }
  });

  it("probe 成功后主机被清空: 点确定只触发表单校验, 不发请求也不弹错误", async () => {
    mockProbe.mockResolvedValueOnce({
      connected: true,
      detected_timezone: "Asia/Shanghai",
      failure_reason: null,
    });
    const errSpy = vi.spyOn(message, "error");
    try {
      renderModal();
      fillMongoFields();
      fireEvent.click(screen.getByTestId("probe-btn"));
      await waitFor(() => expect(getOkButton()).not.toBeDisabled());

      setById("host", "   "); // probe 之后把主机清成空白
      fireEvent.click(getOkButton());

      await waitFor(() => {
        const error = document.querySelector(".ant-form-item-explain-error");
        expect(error?.textContent).toBeTruthy();
      });
      expect(mockAdd).not.toHaveBeenCalled();
      expect(errSpy).not.toHaveBeenCalled();
    } finally {
      errSpy.mockRestore();
    }
  });
});
