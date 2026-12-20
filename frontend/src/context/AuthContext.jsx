import React, { createContext, useContext, useState, useEffect } from 'react';
import { authApi } from '../api/authApi';
import { isBuildingMode } from '../config/appMode';

/**
 * Authentication Context
 * Provides centralized authentication state (user, token, session validation)
 * and authentication methods (login, register, logout) across the application.
 */
const AuthContext = createContext(null);

/**
 * AuthProvider Component
 * Manages token persistence in localStorage and automatically verifies sessions on mount.
 */
export const AuthProvider = ({ children }) => {
  const buildingMode = isBuildingMode();
  const [user, setUser] = useState(null);
  const [token, setToken] = useState(() => (buildingMode ? null : localStorage.getItem('nexavault_jwt_token')));
  const [isLoading, setIsLoading] = useState(() => !buildingMode);
  const [error, setError] = useState(null);

  // Validate stored JWT token on app mount
  useEffect(() => {
    if (isBuildingMode()) {
      setUser(null);
      setToken(null);
      setIsLoading(false);
      return;
    }

    const initializeAuth = async () => {
      const storedToken = localStorage.getItem('nexavault_jwt_token');
      if (storedToken) {
        try {
          const userData = await authApi.getMe(storedToken);
          setUser(userData);
          setToken(localStorage.getItem('nexavault_jwt_token'));
        } catch (err) {
          console.warn('Session verification failed:', err.message);
          // Only clear stored token when the server explicitly rejects credentials/account
          if (err.status === 401 || err.status === 403 || err.status === 400) {
            localStorage.removeItem('nexavault_jwt_token');
            setToken(null);
            setUser(null);
          } else {
            setError(err.message);
          }
        }
      }
      setIsLoading(false);
    };

    initializeAuth();
  }, []);

  const login = async (email, password) => {
    if (isBuildingMode()) {
      const err = new Error('NexaVault is currently in Building Mode. Authentication is temporarily disabled.');
      err.status = 503;
      setError(err.message);
      throw err;
    }
    setError(null);
    try {
      const res = await authApi.login(email, password);
      localStorage.setItem('nexavault_jwt_token', res.access_token);
      if (res.refresh_token) {
        sessionStorage.setItem('nexavault_refresh_token', res.refresh_token);
      }
      setToken(res.access_token);
      setUser(res.user);
      return res.user;
    } catch (err) {
      setError(err.message);
      throw err;
    }
  };

  const register = async (email, password, fullName, role) => {
    if (isBuildingMode()) {
      const err = new Error('NexaVault is currently in Building Mode. Registration is temporarily disabled.');
      err.status = 503;
      setError(err.message);
      throw err;
    }
    setError(null);
    try {
      const res = await authApi.register(email, password, fullName, role);
      localStorage.setItem('nexavault_jwt_token', res.access_token);
      if (res.refresh_token) {
        sessionStorage.setItem('nexavault_refresh_token', res.refresh_token);
      }
      setToken(res.access_token);
      setUser(res.user);
      return res.user;
    } catch (err) {
      setError(err.message);
      throw err;
    }
  };

  const logout = () => {
    const refreshToken = typeof window !== 'undefined' ? sessionStorage.getItem('nexavault_refresh_token') : null;
    void authApi.logout(refreshToken);
    localStorage.removeItem('nexavault_jwt_token');
    if (typeof window !== 'undefined') {
      sessionStorage.removeItem('nexavault_refresh_token');
    }
    setToken(null);
    setUser(null);
    setError(null);
    if (typeof window !== 'undefined' && window.location.hash) {
      window.location.hash = '';
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user: buildingMode ? null : user,
        token: buildingMode ? null : token,
        isAuthenticated: !buildingMode && !!user,
        isLoading,
        error,
        setError,
        login,
        register,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
