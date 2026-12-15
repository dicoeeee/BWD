import { flexRender, getCoreRowModel, useReactTable, type ColumnDef } from "@tanstack/react-table";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/controls";

export function DataTable<T>({ rows, columns, rowId, total, offset, limit, onPage }: {
  rows: T[];
  columns: ColumnDef<T>[];
  rowId: (row: T) => string;
  total: number;
  offset: number;
  limit: number;
  onPage: (offset: number) => void;
}) {
  const table = useReactTable({
    data: rows, columns, getRowId: rowId, getCoreRowModel: getCoreRowModel(),
    manualPagination: true, rowCount: total,
    state: { pagination: { pageIndex: Math.floor(offset / limit), pageSize: limit } },
  });
  return <>
    <div className="overflow-x-auto">
      <table className="w-full table-fixed text-xs">
        <thead>{table.getHeaderGroups().map(group => <tr key={group.id}>
          {group.headers.map(h => <th key={h.id} style={{ width: h.getSize() + "%" }}>
            {flexRender(h.column.columnDef.header, h.getContext())}</th>)}
        </tr>)}</thead>
        <tbody>{table.getRowModel().rows.map(row => <tr key={row.id} className="hover:bg-subtle/60">
          {row.getVisibleCells().map(cell => <td key={cell.id} className="wrap-anywhere">
            {flexRender(cell.column.columnDef.cell, cell.getContext())}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
    <div className="flex items-center gap-2 border-t px-5 py-3 text-secondary">
      第 {offset + 1}–{offset + rows.length} 条，共 {total} 条
      <Button title="上一页" className="icon ml-auto" disabled={!table.getCanPreviousPage()}
        onClick={() => onPage(Math.max(0, offset - limit))}><ChevronLeft /></Button>
      {table.getState().pagination.pageIndex + 1} / {table.getPageCount()}
      <Button title="下一页" className="icon" disabled={!table.getCanNextPage()}
        onClick={() => onPage(offset + limit)}><ChevronRight /></Button>
    </div>
  </>;
}
