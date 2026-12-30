import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { Me } from "@/lib/types";

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me"), staleTime: 60_000 });
/** For showing or hiding controls only. The server enforces every permission itself. */
export const useCan = () => {
  const { data } = useMe();
  return (permission: string) => data?.permissions.includes(permission) ?? false;
};
