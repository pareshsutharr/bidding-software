"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Empty, ErrorState, Loading, PageHeader, Section } from "@/components/common";
import { Pager } from "@/components/pager";
import { RequirementGroups } from "@/components/requirement-groups";
import { api } from "@/lib/api";
import type { MissingSummary, RequirementPage } from "@/lib/types";

const SIZE = 25;

export default function MissingDocumentsPage() {
  const [page, setPage] = useState(1);
  const summary = useQuery({ queryKey: ["missing-summary"], queryFn: () => api<MissingSummary>("/requirements/missing-summary") });
  const list = useQuery({ queryKey: ["requirements-all", "unsettled", page], queryFn: () => api<RequirementPage>(`/requirements?status=unsettled&page=${page}&page_size=${SIZE}`), placeholderData: keepPreviousData });
  return (
    <>
      <PageHeader title="Missing Documents" description="Compulsory documents that are missing, expired, or waiting for you to confirm." />
      {!!summary.data?.kinds.length && (
        <Section title="Needed most" description="Add one of these in Documents and it is suggested for every tender that asks for it." className="mb-5">
          <ul className="flex flex-wrap gap-2 px-5 py-4">{summary.data.kinds.map((k) => <li key={k.doc_type} className="rounded-lg border bg-muted/50 px-3 py-1.5">{k.type_label} <span className="text-muted-foreground">· {k.tenders} {k.tenders === 1 ? "tender" : "tenders"}</span></li>)}</ul>
        </Section>
      )}
      {list.isPending ? <Loading /> : list.isError ? <ErrorState error={list.error} retry={list.refetch} /> : list.data.items.length === 0 ? (
        <Empty>{list.data.without_list ? `Nothing is missing in the lists you have. ${list.data.without_list} accepted tender(s) have no list yet, so they are not counted.` : "Nothing is missing."}</Empty>
      ) : (
        <>
          <RequirementGroups bids={list.data.items} />
          {list.data.without_list > 0 && <p className="mt-3 text-amber-800">{list.data.without_list} accepted tender(s) have no list of documents yet, so they are not counted here.</p>}
        </>
      )}
      {list.data && <Pager page={page} total={list.data.total} size={SIZE} onPage={setPage} />}
    </>
  );
}
