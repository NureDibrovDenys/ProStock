import { request } from './client';
import type { TaskQueueResponse, TaskScanResult, TaskStatus, WarehouseTask } from './types';

/** POST /inbound-orders/{id}/tasks - менеджер створює завдання комірника з проведеної накладної. */
export const createTaskFromInboundOrder = (
  orderId: number,
  payload: { assignee_user_ids?: number[]; priority?: number; notes?: string } = {},
) => request<WarehouseTask>(`/inbound-orders/${orderId}/tasks`, { method: 'POST', body: payload });

/** POST /outbound-orders/{id}/tasks - завдання на відбір за вихідною накладною. */
export const createPickTaskFromOutboundOrder = (
  orderId: number,
  payload: { assignee_user_ids?: number[]; priority?: number; notes?: string } = {},
) => request<WarehouseTask>(`/outbound-orders/${orderId}/tasks`, { method: 'POST', body: payload });

/** GET /outbound-orders/{id}/task - активне завдання на відбір (404, якщо ще немає). */
export const getOutboundOrderTask = (orderId: number) =>
  request<WarehouseTask>(`/outbound-orders/${orderId}/task`);

/** GET /inbound-orders/{id}/task - завдання, створене з накладної (404, якщо ще немає). */
export const getInboundOrderTask = (orderId: number) => request<WarehouseTask>(`/inbound-orders/${orderId}/task`);

/** GET /tasks - черга завдань складу (для комірника - власні та загальна черга). */
export const getTasks = (query: { status?: TaskStatus; warehouse_id?: number; page?: number; page_size?: number } = {}) =>
  request<TaskQueueResponse>('/tasks', {
    query: {
      status: query.status,
      warehouse_id: query.warehouse_id,
      page: query.page,
      page_size: query.page_size,
    },
  });

/** GET /tasks/{id} - деталі завдання з кроками. */
export const getTask = (taskId: number) => request<WarehouseTask>(`/tasks/${taskId}`);

/** POST /tasks/{id}/start - комірник бере завдання в роботу. */
export const startTask = (taskId: number) => request<WarehouseTask>(`/tasks/${taskId}/start`, { method: 'POST' });

/** POST /tasks/{id}/steps/{stepId}/scan - перевірка QR полиці на кроці. */
export const scanStep = (taskId: number, stepId: number, qr: string) =>
  request<TaskScanResult>(`/tasks/${taskId}/steps/${stepId}/scan`, {
    method: 'POST',
    body: { qr },
  });

/** POST /tasks/{id}/steps/{stepId}/complete - підтвердження кроку. */
export const completeStep = (taskId: number, stepId: number, actualQuantity?: number) =>
  request<WarehouseTask>(`/tasks/${taskId}/steps/${stepId}/complete`, {
    method: 'POST',
    body: actualQuantity === undefined ? {} : { actual_quantity: actualQuantity },
  });
