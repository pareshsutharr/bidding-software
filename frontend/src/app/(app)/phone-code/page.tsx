"use client";

import { PageHeader } from "@/components/common";
import { PhoneCode } from "@/components/phone-code";

export default function PhoneCodePage() {
  return (
    <div className="max-w-3xl">
      <PageHeader title="Phone code at login" description="A second step after your password, so that a stolen password alone does not open your account." />
      <div className="panel p-5"><PhoneCode /></div>
    </div>
  );
}
