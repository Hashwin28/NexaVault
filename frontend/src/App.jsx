import React, { Suspense, lazy } from 'react';
import { AuthProvider, useAuth } from './context/AuthContext';
import { ThemeProvider } from './context/ThemeContext';

const Login = lazy(() => import('./pages/Login/Login').then(m => ({ default: m.default || m.Login })));
const StudentDashboard = lazy(() => import('./pages/Student/StudentDashboard').then(m => ({ default: m.default || m.StudentDashboard })));
const StaffDashboard = lazy(() => import('./pages/Staff/StaffDashboard').then(m => ({ default: m.default || m.StaffDashboard })));
const AdminDashboard = lazy(() => import('./pages/Admin/AdminDashboard').then(m => ({ default: m.default || m.AdminDashboard })));

function FullPageLoading({ text = 'Authenticating NexaVault Session...' }) {
  return (
    <div className="min-h-screen bg-canvas flex items-center justify-center text-ink-secondary font-mono text-xs">
      <div className="flex items-center gap-3">
        <div className="w-4 h-4 border-2 border-accent border-t-transparent rounded-full animate-spin"></div>
        <span>{text}</span>
      </div>
    </div>
  );
}

/**
 * AppContent Component
 * 
 * Handles client-side view routing based on authentication and authorization state:
 * - Displays a loading spinner while session verification is in progress.
 * - Redirects unauthenticated users to the Login page.
 * - Routes authenticated users to role-specific views (Student, Staff, or Administrator).
 * - Code-split via React.lazy and Suspense for optimal bundle performance.
 */
function AppContent() {
  const { isAuthenticated, isLoading, user } = useAuth();

  // Show loading indicator while session/token verification is taking place
  if (isLoading) {
    return <FullPageLoading text="Authenticating NexaVault Session..." />;
  }

  // Redirect to login if user is not authenticated
  if (!isAuthenticated) {
    return (
      <Suspense fallback={<FullPageLoading text="Loading authentication portal..." />}>
        <Login />
      </Suspense>
    );
  }

  // Route based on role
  const role = user?.role?.toLowerCase();
  if (role === 'administrator') {
    return (
      <Suspense fallback={<FullPageLoading text="Loading administrator console..." />}>
        <AdminDashboard />
      </Suspense>
    );
  }

  if (role === 'staff' || role === 'teacher') {
    return (
      <Suspense fallback={<FullPageLoading text="Loading staff oversight..." />}>
        <StaffDashboard />
      </Suspense>
    );
  }

  return (
    <Suspense fallback={<FullPageLoading text="Loading student vault..." />}>
      <StudentDashboard />
    </Suspense>
  );
}

/**
 * Root Application Component
 * Wraps the app in the AuthProvider context for global authentication state management.
 */
export function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <AppContent />
      </AuthProvider>
    </ThemeProvider>
  );
}

export default App;
