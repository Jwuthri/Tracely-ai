import { getAuditCatalog } from "@/app/lib/api";
import { Desktop } from "@/app/components/Desktop";

export default async function DesktopPage() {
  const { sandbox } = await getAuditCatalog();
  return <Desktop available={!!sandbox?.available} network={!!sandbox?.network} />;
}
