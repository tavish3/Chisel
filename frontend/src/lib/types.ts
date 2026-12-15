export interface User {
  id: string;
  email: string;
  display_name: string;
  is_demo: boolean;
}

export interface RegisterRequest {
  email: string;
  password: string;
  display_name: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface HealthResponse {
  status: string;
  db: string;
}
