"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Empty, ErrorState, Loading, PageHeader, selectClass } from "@/components/common";
import { Pager } from "@/components/pager";
import { RequirementGroups } from "@/components/requirement-groups";
import { STATUS_TEXT } from "@/components/requirements";
import { api } from "@/lib/api";
import type { RequirementPage } from "@/lib/types";

const SIZE = 25;

export default function RequirementsPage() {
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const query = `page=${page}&page_size=${SIZE}${status && `&status=${status}`}`;
  const list = useQuery({ queryKey: ["requirements-all", query], queryFn: () => api<RequirementPage>(`/requirements?${query}`), placeholderData: keepPreviousData });
  return (
    <>
      <PageHeader title="Document Requirements" description="Every document asked for in the tenders you accepted, soonest deadline first.">
        <select aria-label="Status" className={selectClass} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
          <option value="">All</option>
          {Object.entries(STATUS_TEXT).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </PageHeader>
      {!!list.data?.without_list && <p className="mb-3 text-amber-800">{list.data.without_list} accepted {list.data.without_list === 1 ? "tender has" : "tenders have"} no list yet. Open it, then read its PDF or add the documents by hand.</p>}
      {list.isPending ? <Loading /> : list.isError ? <ErrorState error={list.error} retry={list.refetch} /> : list.data.items.length === 0 ? (
        <Empty href="/my-tenders" action="Open My Tenders">{status ? "Nothing has this status." : "No accepted tender has a list of documents yet."}</Empty>
      ) : <RequirementGroups bids={list.data.items} />}
      {list.data && <Pager page={page} total={list.data.total} size={SIZE} onPage={setPage} />}
    </>
  );
}
