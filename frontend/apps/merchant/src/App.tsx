import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router";
import { useAuth } from "./auth";
import { Layout } from "./components/Layout";
import { AcceptInvite } from "./pages/AcceptInvite";
import { Dashboard } from "./pages/Dashboard";
import { Login } from "./pages/Login";
import { Signup } from "./pages/Signup";
import { StoreDetails } from "./pages/StoreDetails";
import { VerifyEmail } from "./pages/VerifyEmail";
import { useMembership } from "./permissions";

function Gate({
  when,
  redirect,
  children,
}: {
  when: "authenticated" | "anonymous";
  redirect: string;
  children: ReactNode;
}) {
  const { status } = useAuth();
  if (status === "loading") return null;
  return status === when ? children : <Navigate to={redirect} replace />;
}

/** Hides a page the role can't use; the API would refuse it anyway. */
function RequirePermission({
  code,
  children,
}: {
  code: string;
  children: ReactNode;
}) {
  const { ready, can } = useMembership();
  if (!ready) return null;
  return can(code) ? children : <Navigate to="/" replace />;
}

export default function App() {
  return (
    <Routes>
      <Route
        path="/login"
        element={
          <Gate when="anonymous" redirect="/">
            <Login />
          </Gate>
        }
      />
      <Route
        path="/signup"
        element={
          <Gate when="anonymous" redirect="/">
            <Signup />
          </Gate>
        }
      />
      <Route path="/verify-email" element={<VerifyEmail />} />
      <Route path="/invite" element={<AcceptInvite />} />
      <Route
        element={
          <Gate when="authenticated" redirect="/login">
            <Layout />
          </Gate>
        }
      >
        <Route index element={<Dashboard />} />
        <Route
          path="onboarding/store-details"
          element={
            <RequirePermission code="settings.store">
              <StoreDetails />
            </RequirePermission>
          }
        />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
