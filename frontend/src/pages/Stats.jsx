import { Navigate, useLocation } from "react-router-dom";

/* Stats and Storage are one Overview page now (/storage). An old /stats link,
   bookmark or person scope (?person=) lands there. */
export default function Stats() {
  const { search } = useLocation();
  return <Navigate to={`/storage${search}`} replace />;
}
