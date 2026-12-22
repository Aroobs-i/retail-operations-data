CREATE TABLE stores (
    store_id INT PRIMARY KEY,
    store_name TEXT NOT NULL,
    city TEXT NOT NULL
);

CREATE TABLE suppliers (
    supplier_id INT PRIMARY KEY,
    supplier_name TEXT NOT NULL,
    lead_time_days INT NOT NULL CHECK (lead_time_days > 0)
);

CREATE TABLE products (
    product_id INT PRIMARY KEY,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    supplier_id INT NOT NULL REFERENCES suppliers,
    cost_price NUMERIC(10,2) NOT NULL CHECK (cost_price > 0),
    selling_price NUMERIC(10,2) NOT NULL CHECK (selling_price > 0),
    shelf_life_days INT NOT NULL CHECK (shelf_life_days > 0)
);

CREATE TABLE sales (
    sale_date DATE,
    store_id INT REFERENCES stores,
    product_id INT REFERENCES products,
    quantity INT NOT NULL CHECK (quantity >= 0),
    unit_price NUMERIC(10,2) NOT NULL,
    PRIMARY KEY (sale_date, store_id, product_id)
);

CREATE TABLE inventory (
    stock_date DATE,
    store_id INT REFERENCES stores,
    product_id INT REFERENCES products,
    closing_stock INT NOT NULL CHECK (closing_stock >= 0),
    PRIMARY KEY (stock_date, store_id, product_id)
);

CREATE TABLE deliveries (
    delivery_id INT PRIMARY KEY,
    store_id INT NOT NULL REFERENCES stores,
    product_id INT NOT NULL REFERENCES products,
    delivery_date DATE NOT NULL,
    expiry_date DATE NOT NULL,
    quantity INT NOT NULL CHECK (quantity > 0),
    CHECK (expiry_date > delivery_date)
);

CREATE TABLE waste (
    waste_id INT PRIMARY KEY,
    store_id INT NOT NULL REFERENCES stores,
    product_id INT NOT NULL REFERENCES products,
    waste_date DATE NOT NULL,
    quantity INT NOT NULL CHECK (quantity > 0),
    reason TEXT NOT NULL
);

CREATE TABLE targets (
    target_month DATE,
    store_id INT REFERENCES stores,
    category TEXT,
    sales_target NUMERIC(12,2) NOT NULL,
    PRIMARY KEY (target_month, store_id, category)
);