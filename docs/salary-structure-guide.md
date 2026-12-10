# Salary Structure Guide

How to create a salary structure with basic salary and allowances, assign it to an employee, and add monthly commission. Tax (TDS) is calculated automatically on the salary slip.

This works for any salary structure you create yourself, not only the `Nepal Payroll - ...` structures that Nepal HRMS sets up.

1. [Set up an allowance](#part-1-set-up-an-allowance) (once per allowance)
2. [Create the salary structure](#part-2-create-the-salary-structure) (once per type of pay)
3. [Assign it to an employee](#part-3-assign-it-to-an-employee) (once per employee, and on every salary change)
4. [Add monthly commission](#part-4-add-monthly-commission) (every month)
5. [Check the salary slip](#part-5-check-the-salary-slip) (after running payroll)

---

## Part 1: Set up an allowance

**Once per allowance.** Go to **Payroll → Setup → Salary Component → + Add Salary Component**. Skip this part if the allowance already exists (for example **Other Allowance - Salary** is ready to use).

1. Type the allowance name, for example **Transport Allowance**. The Abbr fills in by itself.
2. Set **Type** to **Earning**.
3. Tick **Is Tax Applicable** if the allowance should be taxed.
4. In **Accounts**, click **Add row**, pick your company and its salary expense account (for example **52101 - Salary**).

![Salary Component form with Name, Type, Is Tax Applicable and Accounts highlighted](images/salary-structure/01-component-overview.png)

5. Open the **Condition & Formula** tab and tick **Use Amount from Salary Structure Assignment**. You do not need a formula.
6. Click **Save**.

![Condition and Formula tab with the Use Amount from Salary Structure Assignment checkbox ticked](images/salary-structure/02-component-use-amount.png)

This tick lets you type the amount for each employee on their Salary Structure Assignment.

---

## Part 2: Create the salary structure

**Once per type of pay.** Go to **Payroll → Setup → Salary Structure → + Add Salary Structure**.

1. Give the structure a clear name, for example **Sales Staff - Yarsa Tech Test Company**.
2. Select the **Company**.
3. Keep **Payroll Frequency** as **Monthly**.
4. Open the **Earnings & Deductions** tab.

![New Salary Structure details tab with Name, Company and Payroll Frequency highlighted](images/salary-structure/03-structure-details.png)

5. Under **Earnings**, click **Add row** and pick **Basic Salary - Salary**. Add another row for each allowance the employees get (for example **Other Allowance - Salary**).
6. Under **Deductions**, click **Add row** and pick **TDS**. Leave its amount empty; the tax is calculated for you.
7. Click **Save**, then **Submit**.

![Earnings and Deductions tab with Basic Salary, Other Allowance and TDS rows](images/salary-structure/04-structure-earnings.png)

Only list the components here. Amounts are typed on the assignment in Part 3.

> **Every allowance must be in both places.** An allowance that is on the employee's assignment but missing from the structure is *not paid*. The assignment shows an orange warning when that happens.

---

## Part 3: Assign it to an employee

**Once per employee, and on every salary change.** Go to **Payroll → Salary Structure Assignment → + Add Salary Structure Assignment**.

1. Check that **Company** is the employee's company, then select the **Employee**.
2. Select the **Salary Structure** you created in Part 2.
3. Set **From Date** to the first day of the payroll period the salary starts in.
4. Select the **Income Tax Slab**. For flat 15% TDS, use a slab with a single 15% row (on the test company: **Part Time Income Tax Test**).
5. Check the **Payroll Payable Account** belongs to the same company.

![Salary Structure Assignment with Employee, Salary Structure, From Date, Income Tax Slab and Payroll Payable Account highlighted](images/salary-structure/05-assignment-top.png)

6. In **Nepal Salary Breakdown**, type the monthly **Basic Salary**.
7. In **Other Allowances**, click **Add row** for each allowance: pick the component and type its **Monthly Amount**.
8. Click **Save**, then **Submit**.

![Basic Salary field and Other Allowances table with Other Allowance - Salary 5,000](images/salary-structure/06-assignment-amounts.png)

Example: Basic Salary 10,000 and Other Allowance 5,000.

---

## Part 4: Add monthly commission

**Every month.** Commission changes each month, so it is not typed on the assignment. Go to **Payroll → Additional Salary → + Add Additional Salary**.

1. Select the **Employee** (check the Company first).
2. Set **Salary Component** to **Comission**.
3. Type this month's commission in **Amount**.
4. Set **Payroll Date** to a date inside the payroll month.
5. Tick **Deduct Full Tax on Selected Payroll Date**. Without this tick the tax on the commission is spread over the rest of the fiscal year, and this month's TDS comes out too low.
6. Click **Save**, then **Submit**.

![Additional Salary form with Employee, Comission component, Amount, Payroll Date and the Deduct Full Tax checkbox highlighted](images/salary-structure/07-additional-salary.png)

---

## Part 5: Check the salary slip

**After running payroll.** Run the month's **Payroll Entry** as usual, then open the employee's **Salary Slip** and go to the **Earnings & Deductions** tab.

1. Basic salary, each allowance and the commission appear under **Earnings**.
2. **TDS** appears under **Deductions**. With a flat 15% slab it is 15% of the taxable earnings.

![Salary slip showing Basic Salary 10,000, Other Allowance 5,000, Comission 10,000 and TDS 3,750](images/salary-structure/08-salary-slip.png)

Example result: 25,000 gross, 3,750 TDS (15%), 21,250 net pay.

### If something is missing on the slip

| What you see | Cause |
|---|---|
| An allowance is missing | It is on the assignment but not on the structure, or **Use Amount from Salary Structure Assignment** is not ticked on the component. |
| No TDS, or an "Income Tax Slab not set" error | The assignment has no **Income Tax Slab**, or the structure has no **TDS** row. A Payroll Period must also cover the slip dates. |
| An allowance is not taxed | **Is Tax Applicable** is not ticked on the component. |
| TDS too low in a commission month | The Additional Salary is missing the **Deduct Full Tax on Selected Payroll Date** tick. |

---

## How it works

- Tax comes from Frappe HR's standard method: the **TDS** deduction (variable based on taxable salary) and the **Income Tax Slab** on the assignment. Any earning with **Is Tax Applicable** ticked counts toward taxable income.
- For a component with **Use Amount from Salary Structure Assignment** ticked, the salary slip takes the amount from the matching row of the assignment's **Other Allowances** table, ignoring any formula on the structure row (`nepal_hrms/overrides/salary_slip.py`, `_row_with_assignment_amount`).
- Structures named `Nepal Payroll - ...` add every assignment allowance row to the slip automatically, even if it is not on the structure. Structures with any other name only pay components listed on the structure.
