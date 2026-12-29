import { getMe } from "@/app/lib/auth";
import { FeatureGuide } from "./FeatureGuide";

export const metadata = { title: "Product tour" };

export default async function TourPage() {
  return <FeatureGuide user={(await getMe())?.user_id} />;
}
