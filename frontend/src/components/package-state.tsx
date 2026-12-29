import { Chip } from "@/components/common";

export const PackageState = ({ current }: { current: boolean }) => <Chip dot tone={current ? "green" : "amber"}>{current ? "Up to date" : "Out of date: make a new version"}</Chip>;
